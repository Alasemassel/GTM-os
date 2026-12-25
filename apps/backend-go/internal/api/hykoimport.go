package api

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/wbcrud"
)

// Auto-import: every hykoImportEvery the API copies the research agents' finds from the engine into each workspace's
// workbooks (created if missing): "Competitor issues", "LinkedIn leads", "Starter Pack prospects", "Content ideas"
// and "Events". A find already in its workbook (by its key) is skipped, so whoever runs the agents, from GTM OS or
// the engine itself, the workbooks fill without a click.
// ponytail: in-process ticker, one per api-go replica; dedupe keeps a double run harmless. Move to a
// scheduler job if api-go ever runs more than one replica.

const hykoImportEvery = 5 * time.Minute

// hykoOrg is one organization a finder found (the engine's outreach org). For the Starter Pack finder, State holds a
// two-letter ISO country code and School the organization's type (freelance network, professional association...).
type hykoOrg struct {
	Name    string `json:"name"`
	School  string `json:"school"`
	City    string `json:"city"`
	State   string `json:"state"`
	Size    string `json:"size"`
	Fit     int    `json:"fit"`
	Why     string `json:"why"`
	Contact string `json:"contact"`
	URL     string `json:"url"`
}

// hykoLead is one person the LinkedIn search found (the engine's lead view).
type hykoLead struct {
	Name     string  `json:"name"`
	Headline string  `json:"headline"`
	Profile  string  `json:"profile_url"`
	Topic    string  `json:"topic_label"`
	Kind     string  `json:"kind"`
	Reason   string  `json:"reason"`
	PostURL  string  `json:"post_url"`
	PostText string  `json:"post_text"`
	Posted   *string `json:"posted_at"`
	Status   string  `json:"status"`
}

var nonAlnum = regexp.MustCompile(`[^a-z0-9]+`)

// nonUSPlace is a country or city other than the US named in a lead's headline or post: first messages go to US
// people only (gtm/RULES.md). The finder keeps no location, so a blank Outside US is unknown, not "in the US".
var nonUSPlace = regexp.MustCompile(`(?i)\b(france|paris|lyon|marseille|toulouse|lille|bordeaux|nantes|germany|berlin|munich|` +
	`uk|united kingdom|london|england|scotland|ireland|dublin|spain|madrid|barcelona|italy|milan|rome|netherlands|amsterdam|` +
	`belgium|brussels|switzerland|zurich|geneva|luxembourg|portugal|lisbon|sweden|stockholm|denmark|copenhagen|norway|` +
	`finland|poland|austria|vienna|europe|emea|canada|toronto|montreal|vancouver|australia|sydney|india|bangalore|mumbai|` +
	`uae|dubai|abu dhabi|saudi arabia|riyadh|qatar|doha|morocco|egypt|tunisia|nigeria|kenya|south africa|singapore|` +
	`brazil|mexico)\b`)

// hykoOrgKey is an organization's key: its name without case or punctuation, within its country (two networks in two
// countries may share a name).
func hykoOrgKey(name, country string) string {
	return "org:" + nonAlnum.ReplaceAllString(strings.ToLower(name), "") + "|" + strings.ToUpper(strings.TrimSpace(country))
}

// hykoPersonKey is a person's key: their LinkedIn profile, case-insensitive.
func hykoPersonKey(profile string) string {
	return "person:" + strings.ToLower(strings.TrimSpace(profile))
}

// hykoItem is one find: its row and the keys that mean "already in the workbook".
type hykoItem struct {
	keys []string
	row  *wbcrud.Obj
}

// hykoFeed is one agent's finds and the workbook they go to. rowKeys reads the same keys from a stored row.
type hykoFeed struct {
	kind, workbook, description string
	fetch                       func(context.Context) ([]hykoItem, error)
	rowKeys                     func(str func(string) string) []string
}

// hykoPrune are the feeds whose workbook drops rows the agent no longer has: Issues Radar merges duplicate issues
// after grouping, so its workbook mirrors it. Every other feed keeps every find ever made.
var hykoPrune = map[string]bool{"radar": true}

// hykoFeedsOf are the feeds an agent's finished run refreshes: Starter Pack people come from a LinkedIn search, so a
// finished "linkedin" run refreshes the Starter Pack workbook too.
var hykoFeedsOf = map[string][]string{"linkedin": {"linkedin", "starter"}}

func feedOf(agent, kind string) bool {
	if agent == "" || agent == kind {
		return true
	}
	for _, k := range hykoFeedsOf[agent] {
		if k == kind {
			return true
		}
	}
	return false
}

func (h hykoAgents) feeds() []hykoFeed {
	source := func(str func(string) string) []string { return []string{str("source_url")} }
	return []hykoFeed{
		{"radar", "Competitor issues", "Problems users report with competing AI agent builders and automation platforms, grouped by Issues Radar.",
			h.radarIssues, func(str func(string) string) []string { return []string{str("issue_id")} }},
		// LinkedIn finds are people: allowed by gtm/RULES.md's LinkedIn finder exception (found here, written to by hand).
		{"linkedin", "LinkedIn leads", "People the LinkedIn finder found from public posts: leads and partners. Write the first " +
			"message by hand, from your own LinkedIn account, to US people only; never automated (gtm/RULES.md).", h.linkedinLeads,
			func(str func(string) string) []string { return []string{hykoPersonKey(str("linkedin_url"))} }},
		{"starter", "Starter Pack prospects", "Prospects for the Hyko Starter Pack: organisations that reach independent experts, " +
			"by country (organisation-level contacts only), and independent experts found on LinkedIn (write to them by hand, " +
			"US people only, gtm/RULES.md).", h.starterProspects, func(str func(string) string) []string {
			if str("kind") == "Person" {
				return []string{hykoPersonKey(str("profile"))}
			}
			return []string{hykoOrgKey(str("name"), str("country"))}
		}},
		{"content", "Content ideas", "Questions people ask online, found by the content agent, per audience and topic.", h.contentQuestions, source},
		{"conferences", "Events", "AI, automation and no-code events found by the events finder.", h.boardEvents, source},
	}
}

// textRow makes a workbook row from column/value pairs.
func textRow(kv ...string) *wbcrud.Obj {
	row := wbcrud.NewObj()
	for i := 0; i+1 < len(kv); i += 2 {
		row.Set(kv[i], kv[i+1])
	}
	return row
}

func (h hykoAgents) contentQuestions(ctx context.Context) ([]hykoItem, error) {
	var body struct {
		Questions []struct{ Question, Angle, Audience, Topic, Status, URL string } `json:"questions"`
	}
	if err := h.getJSON(ctx, "/api/content/questions", &body); err != nil {
		return nil, err
	}
	items := make([]hykoItem, 0, len(body.Questions))
	for _, q := range body.Questions {
		items = append(items, hykoItem{[]string{q.URL}, textRow("Question", q.Question, "Angle", q.Angle, "Audience", q.Audience,
			"Topic", q.Topic, "Status", q.Status, "Source URL", q.URL)})
	}
	return items, nil
}

// leads reads one LinkedIn board (lead, partner or starter).
func (h hykoAgents) leads(ctx context.Context, kind string) ([]hykoLead, error) {
	var page struct {
		Leads []hykoLead `json:"leads"`
	}
	err := h.getJSON(ctx, "/api/linkedin/leads?kind="+kind, &page)
	return page.Leads, err
}

func (h hykoAgents) linkedinLeads(ctx context.Context) ([]hykoItem, error) {
	var all []hykoLead
	for _, kind := range []string{"lead", "partner"} { // people asking, and agencies and integrators
		page, err := h.leads(ctx, kind)
		if err != nil {
			return nil, err
		}
		all = append(all, page...)
	}
	items := make([]hykoItem, 0, len(all))
	for _, l := range all {
		posted := ""
		if l.Posted != nil {
			posted = *l.Posted
		}
		items = append(items, hykoItem{[]string{hykoPersonKey(l.Profile)}, textRow("Full name", l.Name, "Headline", l.Headline,
			"LinkedIn URL", l.Profile, "Topic", l.Topic, "Kind", l.Kind, "Why", l.Reason,
			"Outside US", nonUSPlace.FindString(l.Headline+" "+l.PostText), "Post", l.PostText, "Post URL", l.PostURL,
			"Posted", posted, "Status", l.Status)})
	}
	return items, nil
}

// starterProspects are the Starter Pack finder's organisations and the independent experts the LinkedIn search found
// for it (leads of kind starter), one workbook with a Kind column.
func (h hykoAgents) starterProspects(ctx context.Context) ([]hykoItem, error) {
	var body struct {
		Orgs []hykoOrg `json:"orgs"`
	}
	if err := h.getJSON(ctx, "/api/outreach/starter/orgs", &body); err != nil {
		return nil, err
	}
	people, err := h.leads(ctx, "starter")
	if err != nil {
		return nil, err
	}
	items := make([]hykoItem, 0, len(body.Orgs)+len(people))
	for _, o := range body.Orgs {
		fit := ""
		if o.Fit != 0 {
			fit = strconv.Itoa(o.Fit)
		}
		items = append(items, hykoItem{[]string{hykoOrgKey(o.Name, o.State)}, textRow("Kind", "Organisation", "Name", o.Name,
			"Type", o.School, "Country", strings.ToUpper(o.State), "City", o.City, "Size", o.Size, "Fit", fit, "Why", o.Why,
			"Contact", o.Contact, "Source", o.URL)})
	}
	for _, l := range people {
		items = append(items, hykoItem{[]string{hykoPersonKey(l.Profile)}, textRow("Kind", "Person", "Name", l.Name,
			"Headline", l.Headline, "Profile", l.Profile, "Outside US", nonUSPlace.FindString(l.Headline+" "+l.PostText),
			"Post", l.PostText, "Why", l.Reason, "Source", l.PostURL)})
	}
	return items, nil
}

func (h hykoAgents) radarIssues(ctx context.Context) ([]hykoItem, error) {
	var issues []struct {
		ID             int64    `json:"id"`
		Title          string   `json:"title"`
		Theme          string   `json:"theme"`
		Column         string   `json:"column"`
		ComplaintCount int      `json:"complaint_count"`
		Apps           []string `json:"apps"`
		LastFoundAt    *string  `json:"last_found_at"`
	}
	if err := h.getJSON(ctx, "/api/issues", &issues); err != nil {
		return nil, err
	}
	items := make([]hykoItem, 0, len(issues))
	for _, i := range issues {
		last := ""
		if i.LastFoundAt != nil {
			last = *i.LastFoundAt
		}
		id := strconv.FormatInt(i.ID, 10)
		items = append(items, hykoItem{[]string{id}, textRow("Issue", i.Title, "Theme", i.Theme, "Column", i.Column,
			"Complaints", strconv.Itoa(i.ComplaintCount), "Competitors", strings.Join(i.Apps, ", "), "Last found", last, "Issue id", id)})
	}
	return items, nil
}

// boardEvents reads the events board. An event is new by its source URL; later stage changes stay in the engine.
func (h hykoAgents) boardEvents(ctx context.Context) ([]hykoItem, error) {
	var body struct {
		Events []struct {
			Name, City, Country, Topic, Summary, URL, Stage string
			StartDate                                       string `json:"start_date"`
			EndDate                                         string `json:"end_date"`
		} `json:"events"`
	}
	if err := h.getJSON(ctx, "/api/conferences/board", &body); err != nil {
		return nil, err
	}
	items := make([]hykoItem, 0, len(body.Events))
	for _, e := range body.Events {
		items = append(items, hykoItem{[]string{e.URL}, textRow("Event", e.Name, "Start date", e.StartDate, "End date", e.EndDate,
			"City", e.City, "Country", e.Country, "Topic", e.Topic, "Summary", e.Summary, "Stage", e.Stage, "Source URL", e.URL)})
	}
	return items, nil
}

// hykoImporter copies the agents' finds into workbooks: every five minutes for all of them, and at once for an
// agent whose run just ended (the engine says so: POST /internal/agents/v1/finished). One at a time, so the two never
// add the same finds twice.
type hykoImporter struct {
	h   hykoAgents
	d   Deps
	svc *wbcrud.Service
	mu  sync.Mutex
}

func newHykoImporter(h hykoAgents, d Deps) *hykoImporter {
	return &hykoImporter{h: h, d: d, svc: &wbcrud.Service{Pool: d.Pool, Leads: wbcrud.PGLeads{}, Hook: d.automationHook(), Now: time.Now}}
}

// run imports the feeds an agent's run fills ("" for all of them).
func (im *hykoImporter) run(agent string) {
	im.mu.Lock()
	defer im.mu.Unlock()
	for _, f := range im.h.feeds() {
		if !feedOf(agent, f.kind) {
			continue
		}
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
		n, err := im.h.importFeed(ctx, im.d, im.svc, f)
		cancel()
		if err != nil {
			slog.Warn("hyko-agents auto-import failed", "kind", f.kind, "err", err)
		} else if n > 0 {
			slog.Info("hyko-agents auto-import", "kind", f.kind, "workbook", f.workbook, "added", n)
		}
	}
}

func (im *hykoImporter) loop() {
	time.Sleep(30 * time.Second) // the engine starts with the API; its first pass waits for it to be up
	for t := time.NewTicker(hykoImportEvery); ; <-t.C {
		im.run("")
	}
}

func (h hykoAgents) getJSON(ctx context.Context, path string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, h.base+path, nil)
	if err != nil {
		return err
	}
	req.Host = "localhost" // see pass
	resp, err := h.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%s: status %d", path, resp.StatusCode)
	}
	return json.NewDecoder(io.LimitReader(resp.Body, hykoMaxBody)).Decode(out)
}

// importFeed adds the finds of one agent that are not yet in its workbook, in every workspace.
func (h hykoAgents) importFeed(ctx context.Context, d Deps, svc *wbcrud.Service, f hykoFeed) (int, error) {
	items, err := f.fetch(ctx)
	if err != nil || len(items) == 0 {
		return 0, err
	}
	wss, err := gen.New(d.Pool).ListWorkspaceIDs(ctx)
	if err != nil {
		return 0, err
	}
	added := 0
	for _, ws := range wss {
		var id string
		err := svc.WithTx(ctx, ws, func(tx pgx.Tx) error {
			return tx.QueryRow(ctx, `SELECT id FROM workbooks WHERE name = $1 ORDER BY created_at LIMIT 1`, f.workbook).Scan(&id)
		})
		if err == pgx.ErrNoRows {
			wb, cerr := svc.Create(ctx, ws, wbcrud.CreateBody{Name: f.workbook, Source: "empty", Description: f.description})
			if cerr != nil {
				return added, cerr
			}
			id, err = wb.ID, nil
		}
		if err != nil {
			return added, err
		}
		err = svc.WithTx(ctx, ws, func(tx pgx.Tx) error {
			wb, err := svc.Owned(ctx, tx, ws, id, true)
			if err != nil {
				return err
			}
			seen := map[string]bool{}
			current := map[string]bool{}
			for _, it := range items {
				for _, k := range it.keys {
					current[k] = true
				}
			}
			var gone []int64
			rows, err := tx.Query(ctx, `SELECT id, data FROM workbook_rows WHERE workbook_id = $1`, id)
			if err != nil {
				return err
			}
			for rows.Next() {
				var rowID int64
				var data map[string]any
				if err := rows.Scan(&rowID, &data); err != nil {
					rows.Close()
					return err
				}
				keys := f.rowKeys(func(k string) string { s, _ := data[k].(string); return s })
				if hykoPrune[f.kind] && len(keys) > 0 && keys[0] != "" && !current[keys[0]] {
					gone = append(gone, rowID)
					continue
				}
				for _, k := range keys {
					seen[k] = true
				}
			}
			rows.Close()
			if err := rows.Err(); err != nil {
				return err
			}
			if len(gone) > 0 { // items is never empty here, so an agent that answered nothing never empties a workbook
				n, err := svc.DeleteRows(ctx, tx, ws, wb, gone)
				if err != nil {
					return err
				}
				// Workbook lists read the stored count; the import below sets it again when it adds rows.
				q := gen.New(tx)
				total, err := q.CountWorkbookRows(ctx, gen.CountWorkbookRowsParams{WorkbookID: id, WorkspaceID: ws})
				if err == nil {
					err = q.SetWorkbookTotalRows(ctx, gen.SetWorkbookTotalRowsParams{TotalRows: int32(total), WorkbookID: id, WorkspaceID: ws})
				}
				if err != nil {
					return err
				}
				slog.Info("hyko-agents auto-import pruned", "kind", f.kind, "workbook", f.workbook, "removed", n)
			}
			var fresh []*wbcrud.Obj
		next:
			for _, it := range items {
				for _, k := range it.keys {
					if k != "" && seen[k] {
						continue next
					}
				}
				fresh = append(fresh, it.row)
			}
			if len(fresh) == 0 {
				return nil
			}
			file := "hyko-agents-" + f.kind + ".json"
			// No same-website merge: the keys above already keep a find from repeating, and two organizations can
			// share one page, like a directory or a news article.
			out, g, err := wbcrud.Importer{Service: svc}.Import(ctx, tx, ws, wb,
				&wbcrud.ImportRequest{Rows: fresh, CreateColumns: true, Dedupe: false, FileName: &file})
			if err == nil && g != nil {
				err = fmt.Errorf("import refused: %s", g.Detail)
			}
			if err == nil {
				n, _ := out.Get("added")
				added += n.(int)
			}
			return err
		})
		if err != nil {
			return added, err
		}
	}
	return added, nil
}
