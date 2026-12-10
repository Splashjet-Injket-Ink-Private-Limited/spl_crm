# Google Ads lead forms → Enquiry (webhook, real time)

Google sends each lead to us the moment the form is submitted. Nothing polls Google.

## Setup

1. **In ERP** (Enquiry Integration Settings):
   - Enter a long random **Google Ads Webhook Key**, for example from `openssl rand -hex 24`.
   - Tick **Google Ads** and save.
2. **In Google Ads:** open the lead form asset → **Webhook integration (optional)**.
   - Webhook URL: `https://erp.splashjetink.com/api/method/spl_enquiry.api.google_ads.webhook`
   - Key: the same key as in ERP.
   - Press **Send test data**, then save the form.
   - Do this on every lead form you use.
3. **Check:** in ERP open **Integration Request**, Service `SPL Enquiry: Google Ads Lead Form`. The test lead appears there marked `test_lead`. Test leads are **not** saved as Enquiries.

## What is saved

| Enquiry field | From Google |
|---|---|
| Source / Sub source | `Google Ads Lead Form` / `Lead Form` |
| Source reference id | lead_id (a repeat delivery never creates a second Enquiry) |
| full_name, email, phone, city, state, pincode, country, business_name, address, product_of_interest | FULL_NAME (or FIRST + LAST), EMAIL, PHONE_NUMBER, CITY, REGION, POSTAL_CODE, COUNTRY, COMPANY_NAME, STREET_ADDRESS, PRODUCT |
| alt_email, alt_phone | WORK_EMAIL, WORK_PHONE |
| utm_campaign | campaign **ID** (Google sends no campaign name) |
| utm_content | ad group ID (or asset group ID for Performance Max) |
| ad_id, form_id, click_id | creative_id, form_id, gcl_id |
| enquiry_message | campaign ID line, then every other answer as `Question: answer` |
| enquiry_datetime | lead_submit_time, converted from UTC |

Replies to Google:
- **200:** saved, already saved, or a test lead.
- **403:** wrong key. Nothing is stored.
- **404:** switched off.
- **400:** not a lead. Google does not retry.
- **500:** our save failed. The lead is kept in a Failed Integration Request, and Google retries.
