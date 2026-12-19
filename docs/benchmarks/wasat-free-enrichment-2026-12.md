# Free enrichment on Wasat partner organizations (roadmap D2)

Run on 2026-12-20 in the Wasat workspace, zero paid providers ($0.00 estimated and spent).

- **Rows:** 49 MSAs and 57 mosques (TX, NJ, CA, IL, MI), researched earlier from each
  organization's own public pages.
- **Columns:**
  - `enrich_email` waterfall: deep_scraper → jsonld_firmographics → website_scraper →
    email_harvester → ddg_email, with verification.
  - `enrich_about` waterfall: deep_scraper → jsonld_firmographics → website_scraper → ddg_company.

## Fill rate

| Column | MSAs | Mosques | Total |
|---|---|---|---|
| General email found | 38 / 49 (78%) | 57 / 57 (100%) | 95 / 106 (90%) |
| About text found | 19 / 49 (39%) | 22 / 57 (39%) | 41 / 106 (39%) |

"About" misses are mostly sites that return no readable text (Instagram-only MSAs,
JavaScript-heavy mosque sites): `deep_scraper: No data extracted`, `ddg_company: No new
data found`.

## Accuracy of the 95 emails

Checked by comparing the email's domain with the organization's website.

| Result | MSAs | Mosques | Total |
|---|---|---|---|
| Matches the email we researched by hand | 3 | 10 | 13 |
| On the organization's own domain | 13 | 37 | 50 |
| Free mailbox (gmail.com, yahoo.com): plausible for MSAs, cannot be checked automatically | 11 | 2 | 13 |
| No website to compare with (Instagram-only MSAs) | 10 | 2 | 12 |
| Another domain | 1 | 6 | 7 |

**Usable as found:** 63 / 95 (66%) are on the organization's own domain or match the
research.

Of the 7 on another domain:

- **Plausible aliases:** 3 (`maryammosque.org`, `valleyranchmasjid.org`, `lists.uchicago.edu`).
- **Wrong:** 4 (a conference address, a vendor's support desk, `info@example.com`, and a
  school's program inbox). These were rejected in review and marked as errors so nobody
  uses them.

### Wrong answers by provider

| Provider | Wrong answers |
|---|---|
| email_harvester | 3 (picks addresses from search results about other sites) |
| deep_scraper | 2 (includes a template placeholder, `info@example.com`) |
| ddg_email | 1 |
| website_scraper | 1 |

## What to do with this

1. **Before outreach,** use emails on the organization's own domain without further
   checks. Check free mailboxes and "another domain" by hand on the organization's site.
2. **email_harvester** causes most wrong answers for small nonprofits. Consider moving it
   last in the waterfall, or requiring the email domain to match the website domain, for
   Wasat partner lists.
3. **deep_scraper** should never return `example.com`. Treat that as a provider bug worth
   fixing upstream.
4. **"About"** needs a browser-rendered page for many mosque sites. A browser-service
   provider would help.
5. **Re-run monthly.** The "Weekly: refresh partner emails still missing" automation
   covers new gaps.
