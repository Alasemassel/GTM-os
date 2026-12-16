---
name: gtm-draft-outreach
description: Draft a personalised first-touch or follow-up email for one or a few contacts, grounded only in sourced facts, for a human to review and send. Never sends. Use for "draft an email to", "write outreach for", "follow up with".
---

# Draft outreach (never send)

1. Read `gtm/RULES.md` and `gtm/ICP.md`. If the offer is empty, write
   `[OFFER]`, `[PROBLEM]` and `[PROOF]` placeholders; never invent them.
2. For each contact, get the facts: `get_lead_detail` or `get_company`, plus
   the account brief in `out/briefs/` if there is one (else run
   `gtm-account-brief` first).
3. Check the recipient's country against the table in `gtm/RULES.md`:
   - Unknown country, or outside US / UK / France / EU / Middle East: stop.
   - "Consent required" (Germany, Austria, Saudi Arabia, UAE, rest of the
     Middle East, unverified EU countries): stop unless the human confirms
     recorded consent or a prior business relationship.
   - UK: corporate subscribers only; sole traders and partnerships need consent.
   - France: only if the message relates to the person's job; the draft must
     state where we got their address (GDPR Art. 14).
4. Write the draft:
   - Subject under 8 words, no clickbait.
   - 60 to 120 words, in the recipient's business language. One reason to talk now, from a real
     signal. One clear ask.
   - Use only facts with a source. No invented numbers, quotes or customers.
   - Sender identity, postal address placeholder and an opt-out line, plus
     the data-source line for EU recipients.
5. Save to `out/drafts/<date>-<domain>.md` with the facts and sources listed
   under the draft. Tell the human it is ready to review.

Never call `send_email` or `enroll_leads`. Sending is a human action.
