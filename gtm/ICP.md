# Ideal customer profile (ICP): Hyko.ai

Defaults for the GTM skills when a request leaves them out. Source: hyko.ai and
hyko.ai/starter-pack. Items marked **(default, to confirm)** were inferred, not
taken from the site: a human confirms them before they drive a campaign.

## Offer (used only by drafts)

- Product: **Hyko.ai**, the natural no-code AI agent builder, by Bigmama
  technology. You teach an agent a task in plain language in **Learning mode**,
  like a junior freshly hired, then flip it to **Working Mode**.
- Tagline: "Intelligence that transforms humans." Mission: "transform you, not
  just your work."
- Capabilities: Learning mode; **Hyko Browser** (every agent gets a full browser in
  a secure environment); Abilities / MCP integrations "connected in a few clicks,
  with no API keys to hunt down" (Gmail, Sheets, Drive, Notion, Outlook, Linear,
  GitHub, Airtable, Stripe, Excel, OneDrive, Cal.com, Webflow, Supabase, PostHog,
  PayPal, Xero, Zapier, Make, your ERP); **Hyko Brain** (team knowledge as one
  memory); human in the loop ("you approve before anything sends"); sandboxes;
  self-host on AWS, GCP, Azure, your VPC, on-prem or air-gapped ("Your keys, your
  region, your bill"); models from Google, Anthropic, OpenAI, DeepSeek; no lock-in.
- Use cases by department:
  - Finance: invoice reconciliation, PO matching, exception triage, approval routing
  - Sales: lead follow-up, drafting replies, booking calls
  - HR: onboarding
  - Consulting: client delivery, research, deck outlines
  - Marketing: weekly campaign report
  - Media: episode cut-downs, captions
- Pricing (EUR, per user per month): Free €0 (500 credits, 2 agents); Pro €60
  (100k credits, unlimited agents, browser automation, team seats); Custom
  "Let's talk" (pooled credits, dedicated onboarding, on-prem available);
  Self-hosted & Enterprise (VPC or air-gapped, bring your own models and keys,
  audit logs, data residency, SSO/SAML).
- **White label (Enterprise):** an enterprise runs Hyko for its own staff under its own logo and
  brand colours, self-hosted inside its own infrastructure. Source: Hyko team
  (internal, 2026-12-21), not yet on hyko.ai. No published price: "Talk to sales".
- **Starter Pack:** a 6-month guided cohort, at most 10 participants, 45-minute
  weekly or biweekly sessions plus 30 minutes a day. Goal: 4+ operational agents
  ("a goal, not a guarantee"). It ends with Hyko deployed on the participant's own
  infrastructure. Method: SPCP (Subject, Problem, Decomposition, Solution design).
  For "experts ready to change how they work"; no developer skills needed. Apply
  with the form at hyko.ai/starter-pack. Hook: "What problem, if solved, would give
  you a major advantage in your work?"
- Proof we can point to (testimonials, first names only, individual results):
  a CIO built a pentest agent (up to €10K saved versus standard pentest offers,
  5x faster); an independent B2B press officer (5x faster newsletter data, 80% less
  time on LinkedIn posts and press releases); a poultry plant manager (3.5 h a week
  less manual purchase calculation, with an MRP agent). No customer logos or
  company names.
- Calls to action: Start free (hyko.ai); Book a demo / Talk to sales
  (contact@big-mama.io); apply to the Starter Pack; docs.hyko.ai; Discord
  discord.gg/Hup88UmJZG; YouTube @Hyko_ai.

## Who we target

B2B. Segments from the site: professionals, teams, enterprises.

| Segment | Who | Best angle |
|---|---|---|
| Department leaders | Finance, sales, HR and marketing leaders at SMBs and enterprises | The department use case above |
| IT / CIO | CIOs, IT directors, CTOs, especially in regulated or data-sensitive sectors | Self-hosting, data residency, no lock-in |
| Ops leaders | COOs and operations managers | Repetitive multi-tool work, human in the loop |
| Consultancies & agencies | Consulting firms, marketing and communication agencies | Client delivery, research, deck outlines, campaign reports |
| Media | Media and content teams | Episode cut-downs, captions |
| Independent experts | Freelance and independent professionals ready to change how they work | Starter Pack |
| White label | Enterprises that want their own branded AI agent platform for their own staff (not for resale): large groups, banks, telcos, public bodies, large regulated firms **(default, to confirm)** | Hyko under your logo and colours, self-hosted in your own house |

## Competitors (Issues Radar defaults)

The Issues Radar agent tracks complaints about these, to turn them into Hyko
features. Editable on the Agents tab. Source: 2026 comparison articles
(braintrust.dev, activepieces.com, simular.ai, vellum.ai, gumloop.com). Never
attack them or quote numbers about them unless sourced and dated (`RULES.md`).

| Kind | Competitors |
|---|---|
| Agent builders | Lindy, Relevance AI, Gumloop, MindStudio, Dust, Sim AI, Vellum, Stack AI, Botpress, Microsoft Copilot Studio, OpenAI Agent Builder, Mistral Le Chat agents |
| Automation platforms | n8n, Zapier (Zapier Agents), Make, Activepieces |

## Starter Pack fit (Starter Pack prospect finder)

A good Starter Pack prospect is an individual or a very small team:
independent experts, freelance consultants, fractional executives
(CFO, COO, CMO), small consulting boutiques and agency owners, who do expert
knowledge work every week and say they want AI to take over part of it.
No developer skills needed. Signals: posts about wanting to automate their own
work, trying ChatGPT or agents for clients, time lost on reports, research or
admin. Organisation channels that reach them: freelance and independent-expert
networks, professional associations and orders, coworking and founder
communities, consulting boutiques. Fit 5 = independent expert actively asking
how to use AI agents in their work; 1 = large-company employee with no sign of
interest **(default, to confirm)**.

## Default targeting

| Field | Value |
|---|---|
| Countries | EU and France first, UK, US; Middle East and North Africa allowed under the consent rules in `RULES.md` **(default, to confirm)** |
| Company size | SMBs (about 10-500 employees) and enterprises **(default, to confirm)** |
| Titles | CFO, finance/ops manager, head of sales or RevOps, HR lead, marketing lead, COO, CIO/IT director, consulting partner, agency director, independent expert **(default, to confirm)** |
| Signals that mean "now" | hiring for ops or automation roles; an announced AI initiative; a new CIO or COO; data-sovereignty or regulatory pressure (regulated industries) **(default, to confirm)** |
| Exclude | Consumers; anyone in a consent-required country without recorded consent; minors |
| Languages for outreach | English and French |

## Where the data goes

- CRM: OpenGTM workbooks (one per template: department leaders, CIOs, consultancies
  and agencies, Starter Pack candidates, pipeline follow-up) **(default, to confirm)**
- Sequencer: none. A person reviews and sends every message.
