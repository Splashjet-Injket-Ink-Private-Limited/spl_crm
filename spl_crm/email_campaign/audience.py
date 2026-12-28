"""The recipient list: lock a Set from the picked parties of a Locked, Email-type Campaign Maker, then write a campaign's rows from that Set.

The addresses are the ones Campaign Maker's Run already chose (campaign_matching.contacts): nothing is searched again.
"""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from spl_crm.campaign_matching import rules as cm_rules
from spl_crm.email_campaign import CAMPAIGN, RECIPIENT, SET, SET_MEMBER, rules
from spl_crm.email_campaign.settings import get_settings

BATCH = 500


def unsubscribed_among(emails):
	"""The lower-cased addresses (of `emails`) that opted out of campaign emails or of all email."""
	emails = sorted({(e or "").lower() for e in emails if e})
	found = set()
	for i in range(0, len(emails), BATCH):
		part = emails[i : i + BATCH]
		rows = frappe.db.sql(
			"""select distinct lower(email) from `tabEmail Unsubscribe`
			where email in ({0}) and (global_unsubscribe = 1 or reference_doctype = %s)""".format(", ".join(["%s"] * len(part))),
			(*part, CAMPAIGN),
		)
		found.update(r[0] for r in rows)
	return found


def picked_rows(campaign_maker):
	return frappe.db.sql(
		"""select party_type, party, party_name, email from `tabCampaign Maker Result`
		where parent = %s and parenttype = 'Campaign Maker' and parentfield = 'results' and picked = 1
		order by idx asc""",
		(campaign_maker,),
		as_dict=True,
	)


def _locked_email_maker(campaign_maker):
	"""The Campaign Maker's row, once it is known to be a Locked, Email-type one the user may read."""
	if not frappe.has_permission("Campaign Maker", "read", campaign_maker):
		frappe.throw(_("You cannot read Campaign Maker {0}.").format(campaign_maker), frappe.PermissionError)
	cm = frappe.db.get_value("Campaign Maker", campaign_maker, ["title", "campaign_type", "status", "objective_id"], as_dict=True)
	if not cm:
		frappe.throw(_("Campaign Maker {0} not found.").format(campaign_maker))
	if cm.campaign_type != "Email":
		frappe.throw(_("This Campaign Maker is for WhatsApp. Make one with Campaign Type Email to send an email campaign."))
	if cm.status != cm_rules.OPEN:
		frappe.throw(_("Lock the Campaign Maker first, so the picked parties cannot change while the email is sent."))
	return cm


def party_key(row):
	return f"{row.get('party_type') or ''}::{row.get('party') or ''}"


def review_set(campaign_maker):
	"""Who would be in a Set made from the picked parties, and who would be left out (and why). Nothing is saved."""
	_locked_email_maker(campaign_maker)
	rows = picked_rows(campaign_maker)
	if not rows:
		frappe.throw(_("Nobody is picked in this Campaign Maker."))
	planned = rules.plan_recipients(rows, unsubscribed_among(r.email for r in rows))
	for r in planned:
		r["key"] = party_key(r)
	return planned


def create_set(campaign_maker, title, keep):
	"""Lock a Set from the picked parties that are still ticked (`keep`: party keys). Returns the Set's name."""
	cm = _locked_email_maker(campaign_maker)
	frappe.has_permission(SET, "create", throw=True)
	keep = set(keep or [])
	planned = review_set(campaign_maker)
	included = [r for r in planned if r["status"] == rules.R_PENDING and r["key"] in keep]
	if not included:
		frappe.throw(_("Nobody is left in the Set. Tick at least one person who can be emailed."))
	doc = frappe.get_doc({
		"doctype": SET,
		"title": (title or cm.title or campaign_maker)[:140],
		"campaign_maker": campaign_maker,
		"objective_id": cm.objective_id,
		"confirmed_by": frappe.session.user,
		"confirmed_on": now_datetime(),
		"chosen_count": len(planned),
		"included_count": len(included),
		"excluded_count": len(planned) - len(included),
		"note": _("From {0}").format(campaign_maker),
	})
	doc.insert()
	now, user = now_datetime(), frappe.session.user
	fields = ["name", "creation", "modified", "owner", "modified_by", "docstatus", "idx", "recipient_set", "party_type", "party", "party_name", "email"]
	values = [
		(frappe.generate_hash(length=12), now, now, user, user, 0, i, doc.name, r["party_type"], r["party"], r["party_name"], r["email"])
		for i, r in enumerate(included, start=1)
	]
	for i in range(0, len(values), BATCH):
		frappe.db.bulk_insert(SET_MEMBER, fields, values[i : i + BATCH])
	return doc.name


def set_members(set_name):
	return frappe.db.sql(
		"select party_type, party, party_name, email from `tab{0}` where recipient_set = %s order by idx asc".format(SET_MEMBER),
		(set_name,),
		as_dict=True,
	)


def create_from_set(set_name, title=None):
	"""A new Draft campaign for the people of a locked Set. Returns (campaign name, totals)."""
	if not frappe.has_permission(SET, "read", set_name):
		frappe.throw(_("You cannot read Set {0}.").format(set_name), frappe.PermissionError)
	frappe.has_permission(CAMPAIGN, "create", throw=True)
	st = frappe.db.get_value(SET, set_name, ["title", "campaign_maker", "objective_id"], as_dict=True)
	if not st:
		frappe.throw(_("Set {0} not found.").format(set_name))
	rows = set_members(set_name)
	if not rows:
		frappe.throw(_("This Set has nobody in it."))
	planned = rules.plan_recipients(rows, unsubscribed_among(r.email for r in rows))  # an address may have opted out since the Set was locked

	s = get_settings()
	doc = frappe.get_doc({
		"doctype": CAMPAIGN,
		"title": (title or st.title or set_name)[:140],
		"campaign_maker": st.campaign_maker,
		"recipient_set": set_name,
		"objective_id": st.objective_id,
		"status": rules.DRAFT,
		"email_account": s.default_email_account,
		"speed_per_minute": s.default_speed,
		"daily_limit": s.default_daily_limit,
		"send_mode": "Now",
	})
	doc.flags.status_change_ok = True
	doc.insert()
	_insert_recipients(doc.name, planned)
	t = refresh_totals(doc.name)
	return doc.name, t


def _insert_recipients(campaign, planned):
	now, user = now_datetime(), frappe.session.user
	fields = ["name", "creation", "modified", "owner", "modified_by", "docstatus", "idx", "campaign", "party_type", "party", "party_name", "email", "status", "reason"]
	values = [
		(frappe.generate_hash(length=12), now, now, user, user, 0, i, campaign, r["party_type"], r["party"], r["party_name"], r["email"], r["status"], r["reason"][:140])
		for i, r in enumerate(planned, start=1)
	]
	for i in range(0, len(values), BATCH):
		frappe.db.bulk_insert(RECIPIENT, fields, values[i : i + BATCH])


def counts(campaign):
	return dict(frappe.db.sql(f"select status, count(*) from `tab{RECIPIENT}` where campaign = %s group by status", (campaign,)))


def refresh_totals(campaign):
	"""Write the recipient totals onto the campaign (no modified bump) and return them."""
	t = rules.totals(counts(campaign))
	frappe.db.set_value(
		CAMPAIGN,
		campaign,
		{
			"c_total": t["total"],
			"c_pending": t[rules.R_PENDING],
			"c_queued": t[rules.R_QUEUED],
			"c_sent": t[rules.R_SENT],
			"c_failed": t[rules.R_FAILED],
			"c_skipped": t[rules.R_SKIPPED],
			"c_unsubscribed": t[rules.R_UNSUBSCRIBED],
		},
		update_modified=False,
	)
	return t


def first_recipient(campaign):
	"""A recipient to preview with: the first Pending one, else any with an address."""
	for cond in ("status = 'Pending'", "email like '%%@%%'"):
		r = frappe.db.sql(
			f"select party_type, party, party_name, email from `tab{RECIPIENT}` where campaign = %s and {cond} order by idx limit 1",
			(campaign,),
			as_dict=True,
		)
		if r:
			return r[0]
	return None


def pending_count(campaign):
	return cint(frappe.db.count(RECIPIENT, {"campaign": campaign, "status": rules.R_PENDING}))
