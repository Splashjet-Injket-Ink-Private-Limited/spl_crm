app_name = "spl_crm"
app_title = "SPL CRM"
app_publisher = "Splashjet Ink"
app_description = "Incoming enquiry integrations (website form, IndiaMART, Meta Lead Ads, Google Ads) into the Enquiry doctype"
app_email = "support@splashjetink.com"
app_license = "mit"

# splinh provides phone normalisation and Phone Lookup (imported read-only, never edited).
required_apps = ["frappe", "erpnext", "splinh"]


# Hooks are added step by step, each only after approval.

# No scheduled jobs: every source pushes to us in real time (website form, IndiaMART Push API,
# Meta Lead Ads webhook). Nothing polls an external API.
#
# Campaign Maker has no hooks, jobs or index: it searches the live data when you press Run.

# Enquiry emails on info@ (website form mail, IndiaMART buyer mail) -> Enquiry. The hook only checks
# the sender and queues a background job; it never raises. Switches: Enquiry Integration Settings.
doc_events = {
	"Communication": {
		"after_insert": "spl_crm.integrations.email_intake.on_communication",
	},
	# SPL Email Campaign: one-click List-Unsubscribe header on campaign emails only (see email_campaign/unsubscribe.py)
	"Email Queue": {
		"before_insert": "spl_crm.email_campaign.unsubscribe.on_email_queue_insert",
	},
}

# SPL Email Campaign: send a few emails a minute and keep the totals (see email_campaign/engine.py)
scheduler_events = {
	"cron": {
		"* * * * *": ["spl_crm.email_campaign.engine.tick"],
	},
}
