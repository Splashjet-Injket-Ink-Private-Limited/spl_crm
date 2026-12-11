# Facebook / Instagram Lead Ads → Enquiry

How it works:
- **Real time (push):** within a few minutes of someone submitting a lead form, Meta calls our webhook. We read that lead from the Graph API and save it as an Enquiry.
- **Push only:** nothing polls Meta. If our server is down, Meta retries each delivery for up to 36 hours.
- **Past leads (one-time, manual):** Enquiry Integration Settings → **Import past Meta leads**.
  - Choose a start date and the Page ID (Splashjet = `464833870303758`).
  - It reads every lead from every lead form on that Page created on or after that date.
  - Each lead is saved with its **original submission date and time**. Leads already in Enquiry and Meta test leads are skipped, so running it twice is safe.
  - Meta's API only returns recent leads. The summary shows the oldest lead it could read.
  - For older leads, download the CSV from Meta's Leads Center.

Nothing runs until **Meta Lead Ads** is ticked in Enquiry Integration Settings.

## What is saved on the Enquiry

| Enquiry field | From Meta |
|---|---|
| Source | `Instagram Form` if the lead's platform is `ig`, otherwise `Facebook Form` |
| Sub source | `Lead Form` |
| Source reference id | lead id (a repeat delivery never creates a second Enquiry) |
| full_name, email, phone, city, state, pincode, country, business_name, whatsapp_no | standard form questions (`full_name` or first + last name, `email`, `phone_number`, `city`, `state`, `zip_code`/`post_code`, `country`, `company_name`, `whatsapp_number`) |
| alt_email, alt_phone | `work_email`, `work_phone_number` |
| utm_campaign | campaign name |
| utm_content | ad set name |
| ad_id, ad_name, form_id | ad and form |
| utm_source | `facebook` or `instagram` |
| campaign | the ERPNext Campaign of the same name, **only if it already exists** |
| enquiry_message | Campaign and Ad lines, then every custom question as `Question: answer` |
| enquiry_datetime | when the lead was submitted (converted to the system time zone) |
| data_consent_to_response | 1 (the person submitted the form). Marketing consent is not assumed. |
| raw_payload | the full lead as Meta returned it |

Existing-party matching (Existing Customer / Lead / Contact / Repeat Enquiry) runs as for every other source. It only tags the Enquiry and never creates a Lead or Customer.

## One-time setup in Meta (done by a Page admin who can advertise)

1. **Create or choose an app** at developers.facebook.com of type Business. Copy its **App Secret** (App settings → Basic).
2. **Choose a Verify Token:** any long random string you make up.
3. **Get a token** with `leads_retrieval`, `pages_manage_metadata`, `pages_show_list`, `pages_read_engagement` and `ads_management`:
   - a long-lived **Page access token**, or
   - a Business Manager **System User** token (does not expire).
4. **Fill in ERP** (Enquiry Integration Settings):
   - Meta App Secret, Meta Verify Token, Meta Page Access Token.
   - Graph version: leave blank (v27.0).
   - Then tick **Meta Lead Ads** and save.
5. **Add the webhook in Meta:** App Dashboard → Webhooks → **Page** → Subscribe.
   - Callback URL: `https://erp.splashjetink.com/api/method/spl_crm.api.meta.webhook`
   - Verify token: the same string as step 2.
   - Then subscribe to the field **leadgen**.
6. **Subscribe the Page to the app:**
   `POST https://graph.facebook.com/v27.0/{page-id}/subscribed_apps?subscribed_fields=leadgen&access_token={page-token}` → `{"success": true}`
7. **CRM access:** in Business Settings → Integrations → **Leads Access**, make sure the app (or the token's user) is allowed. If leads access was never customised, every Page admin already has it.
8. **Test** with the Lead Ads Testing Tool (developers.facebook.com/tools/lead-ads-testing). The app must be **Live**; the tool does not work in development mode. A test lead shows as an organic lead with no campaign.

## Where to look when something is wrong

Go to **Integration Request**, filter Service:
- `SPL CRM: Meta Webhook`: every notification Meta sent.
- `SPL CRM: Meta Lead Ads`: every lead read from the Graph API, plus one summary per import (forms, leads, saved, already_saved, test_leads_skipped, failed, oldest_lead, per_form).

A rejected or expired token also writes an **Error Log** titled "spl_crm: Meta token rejected or expired".

Responses to Meta:
- 404: Meta Lead Ads is switched off.
- 403: bad signature or bad verify token. Nothing is stored.
- 500: could not queue. Meta retries for up to 36 hours.
