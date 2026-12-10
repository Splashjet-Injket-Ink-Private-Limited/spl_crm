# SPL Enquiry

Brings incoming enquiries from external sources into the existing **Enquiry** doctype on
erp.splashjetink.com and tags each one as a new or an existing party.

- Sources (each switched off by default): website form, IndiaMART Push API, Meta Lead Ads, Google Ads. Every source pushes in real time; nothing is polled.
- It only **tags** enquiries (match status, lead, contact, customer). It never creates a Customer or Lead.
- It does not own, change or delete the Enquiry doctype or its existing custom fields.
- Depends on `splinh` for phone normalisation and Phone Lookup (imported read-only).

Status: skeleton only (step 1). Not installed.
