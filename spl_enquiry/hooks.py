app_name = "spl_enquiry"
app_title = "SPL Enquiry"
app_publisher = "Splashjet Ink"
app_description = "Incoming enquiry integrations (website form, IndiaMART, Meta Lead Ads, Google Ads) into the Enquiry doctype"
app_email = "support@splashjetink.com"
app_license = "mit"

# splinh provides phone normalisation and Phone Lookup (imported read-only, never edited).
required_apps = ["frappe", "erpnext", "splinh"]

# Hooks are added step by step, each only after approval.

# IndiaMART pull: every 10 minutes. Does nothing unless "IndiaMART" is ticked in
# Enquiry Integration Settings; the job itself never calls IndiaMART within 5 minutes of the last call.
# Meta Lead Ads: leads arrive in real time through the webhook (spl_enquiry.api.meta.webhook).
# Every hour, as a safety net, the last 48 hours of leads are read from every lead form and any the
# webhook missed are saved. Does nothing unless "Meta Lead Ads" is ticked.
scheduler_events = {
	"cron": {
		"*/10 * * * *": ["spl_enquiry.integrations.indiamart.pull"],
	},
	"hourly": ["spl_enquiry.integrations.meta.sweep"],
}
