# SPL CRM

Brings incoming enquiries from external sources into the existing **Enquiry** doctype on
erp.splashjetink.com and tags each one as a new or an existing party.

- Sources (each switched off by default): website form, IndiaMART Push API, Meta Lead Ads, Google Ads. Every source pushes in real time; nothing is polled.
- It only **tags** enquiries (match status, lead, contact, customer). It never creates a Customer or Lead.
- It does not own, change or delete the Enquiry doctype or its existing custom fields.
- Depends on `splinh` for phone normalisation and Phone Lookup (imported read-only).

## Campaign Maker (keyword search)

Find parties by keywords across Lead, Customer, Quotation, Opportunity, Enquiry (+ Address, Contact, Notes/Comments,
Call Logs). Doctype **Campaign Maker**: tick the modules, type comma-separated **AND** keywords (all required) and
**OR** keywords (optional, they raise the match %), press **Run**. Whole words only, any capitals: `canon` never finds
`cannon`. A keyword with spaces is a phrase. One result row per party (a Lead that became a Customer counts once).

It is a plain live search: no index, no build, no hooks, no scheduled jobs. Run scans each ticked table once with a
whole-word REGEXP for all keywords, groups the hits per party, applies AND / OR, then re-checks the shown rows word by word
(tokenizer.field_hits) and highlights where each keyword was found. Typical time on the live data: 15 to 50 seconds for
all modules (fewer modules = faster; one module such as Lead only takes about 4 seconds).

Code: `spl_crm/campaign_matching/` (tokenizer, sources, query). Offline tests:
`python -m unittest spl_crm.tests.test_campaign_matching_offline`.

Status: installed on the site; the enquiry integrations above are unchanged.
