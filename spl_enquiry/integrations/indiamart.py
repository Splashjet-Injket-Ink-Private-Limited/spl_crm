"""IndiaMART Lead Manager -> Enquiry: lead mapping for the Push API (spl_enquiry.api.indiamart.push).

Docs checked 2026-12-10 (page updated June 1, 2026):
https://dev-help.indiamart.com/knowledge-base/integration-of-indiamarts-lead-manager-crm-push-api-with-third-party-crms-real-time-push-of-leads/
  - IndiaMART POSTs each new lead as JSON {"CODE": 200, "STATUS": "SUCCESS", "RESPONSE": {lead}}
    (their sample shows it inside an envelope whose "body" holds that object; both shapes are read)
  - HTTP 200 = received. Otherwise they retry; push is deactivated after 48 hours of failures.
  - No signature or auth header is offered, so our URL carries a secret token.
  - QUERY_TYPE: W direct enquiry, B buy-lead, P PNS call, WA WhatsApp, BIZ catalog view.
Nothing polls IndiaMART.
"""

import frappe
from frappe.utils import get_datetime

DEFAULT_NAME = "IndiaMART Buyer"
MAX_TEXT = 2000
MAX_MESSAGE = 10000

# QUERY_TYPE -> (Enquiry source, sub_source)
QUERY_TYPES = {
	"W": ("Indiamart-Enquiry", "Direct Enquiry"),
	"B": ("Indiamart-Buy Leads", "BuyLead"),
	"P": ("Indiamart-Enquiry", "Call"),
	"WA": ("Indiamart-Enquiry", "WhatsApp"),
	"BIZ": ("Indiamart-Enquiry", "Catalog View"),
}
UNKNOWN_TYPE = ("Indiamart-Enquiry", "Other")


# ---------------------------------------------------------------- pure helpers (tested offline)


def source_for(query_type):
	return QUERY_TYPES.get(str(query_type or "").strip().upper(), UNKNOWN_TYPE)


def _s(v, cap=MAX_TEXT):
	v = "" if v is None else str(v).strip()
	return v[:cap] or None


def map_record(rec, country_name=None):
	"""(source, sub_source, ref_id, Enquiry field values) for one IndiaMART lead."""
	source, sub_source = source_for(rec.get("QUERY_TYPE"))
	name = _s(rec.get("SENDER_NAME"))
	subject = _s(rec.get("SUBJECT"))
	message = _s(rec.get("QUERY_MESSAGE"), MAX_MESSAGE)
	query_time = rec.get("QUERY_TIME")

	data = {
		"full_name": None if (name or "").lower() == DEFAULT_NAME.lower() else name,
		"business_name": _s(rec.get("SENDER_COMPANY")),
		"phone": _s(rec.get("SENDER_MOBILE")),
		"alt_phone": _s(rec.get("SENDER_MOBILE_ALT")) or _s(rec.get("SENDER_PHONE")) or _s(rec.get("SENDER_PHONE_ALT")),
		"email": _s(rec.get("SENDER_EMAIL")),
		"alt_email": _s(rec.get("SENDER_EMAIL_ALT")),
		"address": _s(rec.get("SENDER_ADDRESS")),
		"city": _s(rec.get("SENDER_CITY")),
		"state": _s(rec.get("SENDER_STATE")),
		"pincode": _s(rec.get("SENDER_PINCODE")),
		"country": country_name or _s(rec.get("SENDER_COUNTRY_ISO")),
		"product_of_interest": _s(rec.get("QUERY_PRODUCT_NAME")),
		"product_vertical": _s(rec.get("QUERY_MCAT_NAME")),
		"subject": subject,
		"enquiry_message": "\n\n".join(p for p in (subject, message) if p)[:MAX_MESSAGE] or None,
		"emailphone_number_enquiry_received": _s(rec.get("RECEIVER_MOBILE")),
		"enquiry_datetime": get_datetime(query_time) if query_time else None,
	}
	return source, sub_source, _s(rec.get("UNIQUE_QUERY_ID")), {k: v for k, v in data.items() if v not in (None, "")}


def extract_leads(payload):
	"""The lead dicts in one push body. Accepts {CODE, STATUS, RESPONSE} or IndiaMART's sample
	envelope {..., "body": {CODE, STATUS, RESPONSE}}; RESPONSE may be one lead or a list."""
	if not isinstance(payload, dict):
		return []
	if isinstance(payload.get("body"), dict) and "RESPONSE" not in payload:
		payload = payload["body"]
	leads = payload.get("RESPONSE")
	if isinstance(leads, dict):
		leads = [leads]
	return [r for r in leads or [] if isinstance(r, dict)]


def _country(iso):
	iso = str(iso or "").strip().lower()
	if not iso:
		return None
	return frappe.db.get_value("Country", {"code": iso}, "name")
