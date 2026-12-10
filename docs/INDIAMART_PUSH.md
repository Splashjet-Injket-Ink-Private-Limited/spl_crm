# IndiaMART → Enquiry (Push API, real time)

IndiaMART sends each new lead to us the moment it arrives. Nothing polls IndiaMART.

## Setup

1. **Fill in ERP** (Enquiry Integration Settings):
   - Choose a long random **IndiaMART Push Token**, at least 32 characters, letters and digits only. For example, run `openssl rand -hex 24` and paste the result.
   - Tick **IndiaMART** and save.
2. **In IndiaMART:** seller.indiamart.com → Lead Manager → ⋮ → **Import/Export Leads** → **Push API**.
   - Choose **Other**, enter platform name `Splashjet ERP` and this URL:
     `https://erp.splashjetink.com/api/method/spl_enquiry.api.indiamart.push?token=<your token>`
   - Confirm with the OTP sent to the primary mobile.
3. **Test:** press **Test** in the IndiaMART panel, then check **Integration Request** (Service `SPL Enquiry: IndiaMART`) in ERP.

IndiaMART offers no signature, so **the URL is the password**. Share it with no one. If it leaks, change the token in ERP and update the URL in IndiaMART.

## What is saved

| QUERY_TYPE | Source | Sub source |
|---|---|---|
| W | Indiamart-Enquiry | Direct Enquiry |
| B | Indiamart-Buy Leads | BuyLead |
| P | Indiamart-Enquiry | Call |
| WA | Indiamart-Enquiry | WhatsApp |
| BIZ | Indiamart-Enquiry | Catalog View |
| other | Indiamart-Enquiry | Other |

The rest of the lead fills these Enquiry fields:
- Buyer name (blank when it is "IndiaMART Buyer"), company, mobile, alternate phone, email and alternate email.
- Address, city, state, pincode and country.
- Product and product category; subject plus message as the enquiry message; the receiving mobile; the enquiry time.

The lead's `UNIQUE_QUERY_ID` is the reference, so a repeat push never creates a second Enquiry. Existing-party matching only tags the Enquiry.

## Replies to IndiaMART

- **200:** saved, already saved, or the body held no lead (logged as Failed).
- **403:** wrong token. Nothing is stored.
- **404:** IndiaMART is switched off in ERP. IndiaMART will retry, and **switches push off after 48 hours of failures**, so do not leave it unticked while push is active in IndiaMART.
- **500:** our save failed. The lead is kept in a Failed Integration Request, and IndiaMART will retry.

Leads from before push was activated are not sent by push; IndiaMART says those are only available through its Pull API.
