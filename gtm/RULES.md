# GTM-os operating rules

Every GTM skill reads this file and `gtm/ICP.md` first. It says what an agent may
do on our behalf. Scope: **United States, United Kingdom, France, the rest of the
EU, and the Middle East.** Other countries are out of scope: refuse and ask.

Not legal advice. Rows marked **unverified** were not confirmed against a primary
source; treat them as "consent required" until a human checks them.

## Always

- Stay generic: take targeting from the request, then from `gtm/ICP.md`
  defaults. Empty fields are fine. Ask only when the request leaves out
  something the task cannot do without (e.g. no country or industry at all
  for a list). Never invent an offer, customers or proof.
- Work from OpenGTM data through the `opengtm` MCP tools. Say which tool every
  number came from.
- Before anything that spends provider credits (`enrich_company`, `verify_email`,
  running a workbook), call `estimate_run_cost` or state the expected count,
  and get an explicit "yes" from the human.
- Keep personal data (names, emails, phones) out of git. Drafts and exports go
  to `out/` (gitignored).
- Find the recipient's country before drafting. Unknown country = do not draft.

## Never (no override)

- Send anything: no email, no LinkedIn message, no sequencer enrolment. Agents
  draft; a human sends. `send_email` and `enroll_leads` also ask for approval
  in `.claude/settings.json`.
- Automate LinkedIn in any form (LinkedIn User Agreement §8.2), or scrape
  behind a login or with fake accounts.
- Cold SMS or cold calls with an artificial voice, anywhere.
- Invent facts about a company or a person. If a source does not say it, the
  draft does not say it.
- Cold email to a country whose row below says **consent required**, unless the
  human confirms recorded consent or a prior business relationship.

## Ask first (human approval, then note who approved and on what basis)

- Every cold email, in every country, even where the row below says allowed.
- Buying lead data or adding a paid provider: on purchase we become responsible
  for the data (GDPR controller), whatever the vendor promises.
- Creating automations, destinations, or anything that writes to a CRM.

## Wasat claims (pre-launch, not SEC-registered)

Every draft, post, column prompt and brief about Wasat follows these. A compliance
reviewer signs off before anything is published or sent.

- Say what Wasat is **designed to** do, and that it is **coming soon**. Never
  say it manages money, has clients or is available today.
- Never state or imply returns, performance, "beats the market", or use the
  illustrative portfolio figures from getwasat.com outside their disclaimer.
- Never say "guaranteed halal", "certified" or name a Shariah board unless
  the website already does. The screening is "based on AAOIFI criteria".
- No numbers about competitors unless sourced and dated (e.g. a Form ADV); no
  attacks on competitors, only what Wasat is designed to do differently.
- Where scholars differ (401(k)s, purification, crypto), say so; never give a
  religious ruling.
- Mention a holding or screening result only when the Issue Radar holdings
  screen has a recorded ruling for it.
- Reach individuals only through their own sign-up (waitlist, community,
  events) or an organization's published general contact. Never a scraped
  personal email or phone, and never minors.
- Every email carries the sender's identity, Wasat's postal address and an
  opt-out (CAN-SPAM), plus: "Wasat is not yet registered as an investment
  adviser and does not currently provide investment advice."

## Cold B2B email by region

| Region | Cold B2B email | Must have in every message | Max penalty |
|---|---|---|---|
| **United States** | Allowed (opt-out regime, B2B included) | Accurate sender and subject, identified as an ad, valid postal address, working opt-out honoured within 10 business days | USD 53,088 per email |
| **United Kingdom** | Allowed to **corporate subscribers** only. Sole traders and ordinary partnerships count as individuals: consent required, and an email address does not tell you which | Sender identity, opt-out; UK GDPR legitimate-interest assessment documented | £17.5m or 4% of global turnover (PECR) |
| **France** | Allowed on **legitimate interest** if the message relates to the person's job | Sender identity, simple free opt-out in every message, person informed (incl. data source) at the latest at first contact | €20m or 4% of global turnover (GDPR) |
| **Germany, Austria** | **Consent required**, even B2B | — | — |
| **Other EU countries** | **Unverified** per country (ePrivacy leaves B2B to each state): ask before the first send to a new country | As France at minimum | €20m or 4% (GDPR) |
| **Saudi Arabia** | **Consent required** when there is no prior dealing with the recipient | Sender name shown clearly, opt-out as easy as opt-in, stop at once on request, keep proof of consent | SAR 5m, doubled on repeat |
| **UAE** | **Treat as consent required** (law is consent-based; marketing exceptions unverified) | Sender identity, opt-out | Unverified |
| **Qatar, Bahrain, Oman, Egypt, Israel, rest of Middle East** | **Unverified: treat as consent required** | — | — |

### Notes per region

**United States (CAN-SPAM).** The FTC: "The CAN-SPAM Act doesn't require
initiators of commercial email to get recipients' consent" and "The law makes no
exception for business-to-business email."
[FTC guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)

**United Kingdom (PECR + UK GDPR).** ICO: unsolicited marketing email to
corporate subscribers is allowed "without consent or a soft opt-in". PECR ≠ UK
GDPR: a documented legitimate-interest assessment and Art. 13/14 transparency are
still needed. Unverified entity type = refuse.

**France (CNIL, art. L34-5 CPCE, GDPR).**
- Professionals must be able to object; private individuals must consent first.
  Prospecting can rest on legitimate interest when "l'objet de la sollicitation
  est en rapport avec la profession de la personne démarchée".
  [CNIL](https://www.cnil.fr/fr/la-prospection-commerciale-par-courrier-electronique)
- Every message shows who sends it and lets the person refuse further messages
  "par un moyen simple". Use an unticked box for objection; pre-ticked consent
  boxes are forbidden.
- Generic addresses (contact@, info@) are company data and fall outside these
  rules. Named addresses (firstname.lastname@) are personal data.
- Bought or third-party data: the person must have been informed their address
  could be used for prospecting and be able to object. GDPR Art. 14: tell them
  the legitimate interest and **the source of the data**, at the latest at the
  first message.
- Guessed ("reconstructed") emails such as name@company: possible on legitimate
  interest case by case, not automatic. Only if a first contact actually follows
  within a reasonable time; never for people who hide their contact details;
  exclude at once after an objection.
  [CNIL, Oct 2026](https://www.cnil.fr/fr/reconstitution-adresses-professionnelles-quel-cadre)
- Recent CNIL prospecting fines: €525,000 (Apr 2024), €80,000 (May 2025),
  €17,000 (Sep 2025). [CNIL sanctions](https://www.cnil.fr/fr/thematique/cnil/sanctions)

**Rest of the EU (GDPR + national ePrivacy laws).** GDPR Art. 6(1)(f), 14 and 21
apply everywhere: right to object to direct marketing "at any time", stated
clearly at the latest at first contact (Art. 21(4)). Germany and Austria require
consent even for B2B (UWG §7(2)(2) in Germany). Other member states not yet
checked.

**Saudi Arabia (PDPL, Implementing Regulation).** Art. 25 bars using personal
contact channels, "including postal and email addresses", for advertising without
the recipient's consent. Regulation Art. 28(1) requires consent "where there is no
prior dealing" between sender and recipient. Purchased or scraped data: inform
the person of the source within 30 days (Reg. Art. 4(3)). Regulator: SDAIA.
[PDPL](https://dgp.sdaia.gov.sa/wps/portal/pdp/knowledgecenter/details/PDPL),
[Regulation](https://dgp.sdaia.gov.sa/wps/portal/pdp/knowledgecenter/details/PDPL2)

**UAE (Federal Decree-Law 45/2021).** The government summary says the law
"prohibits the processing of personal data without the consent of its owner",
with exceptions; regulator: UAE Data Office. The marketing articles were not read.
[u.ae](https://u.ae/en/about-the-uae/digital-uae/data/data-protection-laws)

**To verify before first use:** other EU member states, UAE marketing articles,
Qatar (Law 13/2016), Bahrain (Law 30/2018), Oman (RD 6/2022), Egypt
(Law 151/2020), Israel (Communications Law s.30A). Record the source here when
done.

_Last checked: 2026-12-16._
