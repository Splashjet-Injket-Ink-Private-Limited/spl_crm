"""Unsubscribe for campaign emails.

- Every campaign email carries Frappe's footer unsubscribe link, pointed at unsubscribe() below.
- Email Queue before_insert adds the List-Unsubscribe + List-Unsubscribe-Post headers (Gmail / Yahoo one-click rule) with
  the same signed link, for the person engine.send_one is queueing (one email per person; an Always BCC copy
  carries the same link).
- unsubscribe() accepts GET (the link) and POST (one-click from the mail app). Frappe's own handler accepts GET only.
  It records an Email Unsubscribe against SPL Email Campaign: that stops every later campaign email to the address but
  not invoices, notifications or replies (a global unsubscribe would stop those too).
"""

import hmac
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.email.queue import get_unsubcribed_url
from frappe.utils import cstr
from frappe.utils.verified_command import _sign_message

from spl_crm.email_campaign import CAMPAIGN, RECIPIENT, rules

METHOD = "/api/method/spl_crm.email_campaign.unsubscribe.unsubscribe"


def link(campaign, email):
	return get_unsubcribed_url(CAMPAIGN, campaign, email, METHOD, None)


def on_email_queue_insert(doc, method=None):
	"""Email Queue before_insert. Never raises: a failure here must not stop the email."""
	try:
		if doc.get("reference_doctype") != CAMPAIGN or not doc.get("reference_name"):
			return
		# The person: engine.send_one names them in frappe.flags while it queues (the To header is only Frappe's
		# <!--recipient--> placeholder here, and the recipients table also holds the account's Always BCC, if set).
		person = (frappe.flags.get("spl_email_recipient") or "").lower()
		if not person or person not in [(r.recipient or "").lower() for r in doc.get("recipients") or []]:
			return
		doc.message = rules.add_list_unsubscribe(doc.message, link(doc.reference_name, person))
	except Exception:
		frappe.log_error(title="spl_crm: List-Unsubscribe header failed")


def _valid(email, doctype, name, signature):
	params = urlencode({"email": cstr(email), "doctype": cstr(doctype), "name": cstr(name)})
	return bool(signature) and hmac.compare_digest(cstr(signature), _sign_message(params))


def record(email, campaign):
	"""Save the opt-out (once) and mark the address's not-yet-sent rows in every campaign."""
	email = (email or "").strip().lower()
	if not frappe.db.exists("Email Unsubscribe", {"email": email, "reference_doctype": CAMPAIGN, "reference_name": campaign}):
		frappe.get_doc({
			"doctype": "Email Unsubscribe",
			"email": email,
			"reference_doctype": CAMPAIGN,
			"reference_name": campaign,
		}).insert(ignore_permissions=True)
	frappe.db.sql(
		f"update `tab{RECIPIENT}` set status = %s, reason = 'Unsubscribed' where email = %s and status = %s",
		(rules.R_UNSUBSCRIBED, email, rules.R_PENDING),
	)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def unsubscribe(email=None, doctype=None, name=None, **kwargs):
	signature = frappe.form_dict.get("_signature") or kwargs.get("_signature")
	one_click = frappe.request and frappe.request.method == "POST"
	if doctype != CAMPAIGN or not email or not _valid(email, doctype, name, signature):
		if one_click:
			frappe.local.response["http_status_code"] = 400
			return "invalid"
		frappe.respond_as_web_page(_("Invalid Link"), _("This link is invalid or expired."), indicator_color="red", http_status_code=400)
		return
	record(email, name)
	frappe.db.commit()  # nosemgrep: a guest request, nothing else commits it
	if one_click:
		return "ok"
	frappe.respond_as_web_page(
		_("Unsubscribed"),
		_("{0} will not receive these campaign emails any more.").format(frappe.utils.escape_html(email)),
		indicator_color="green",
	)
