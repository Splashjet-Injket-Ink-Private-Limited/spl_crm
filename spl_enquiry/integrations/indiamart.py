"""IndiaMART Lead Manager -> Enquiry, by scheduled pull (CRM Listing API v2).

Docs checked 2026-12-10: https://dev-help.indiamart.com/knowledge-base/lms-crm-integration-v2/
  GET https://mapi.indiamart.com/wservce/crm/crmListing/v2/?glusr_crm_key=&start_time=&end_time=
  - at least 5 minutes between calls; more than 5 calls in a minute blocks the key for 15 minutes
  - window at most 7 days; data only for the last 365 days; times are IST
  - CODE 200 data, 204 no leads, 400 bad window, 401 key wrong/expired, 429 too fast, 500 their error
  - the key expires after 7 days without use

Flow: scheduler (every 10 min) -> pull() enqueues one deduplicated job on the long queue ->
run_pull(): window = last_fetched - 10 min overlap -> now (capped at 7 days, so a long outage is
caught up window by window); each lead -> create_enquiry (idempotent on UNIQUE_QUERY_ID).
last_fetched advances only after a 200/204. A lead that fails to save is kept (raw) in its own
Failed Integration Request and does not stop the others.
"""

import datetime

import frappe
import requests
from frappe.utils import get_datetime, now_datetime

from spl_enquiry.enquiry_service import create_enquiry
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import DOCTYPE, get_secret, is_enabled

API_URL = "https://mapi.indiamart.com/wservce/crm/crmListing/v2/"
LOG_SOURCE = "IndiaMART"
OVERLAP = datetime.timedelta(minutes=10)
MAX_WINDOW = datetime.timedelta(days=7)
MAX_HISTORY = datetime.timedelta(days=364)
FIRST_RUN_LOOKBACK = datetime.timedelta(days=1)
MIN_GAP_SECONDS = 5 * 60
BLOCK_BACKOFF_SECONDS = 15 * 60
HTTP_TIMEOUT = 60
LAST_CALL_KEY = "spl_enquiry:indiamart:last_call"
BACKOFF_KEY = "spl_enquiry:indiamart:backoff"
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


def fmt(dt):
	"""IndiaMART's time format as in its examples: 01-Jan-202209:00:00 (IST, no space)."""
	return dt.strftime("%d-%b-%Y%H:%M:%S")


def compute_window(last_fetched, now):
	"""(start, end) for the next call. Overlaps the previous end, never longer than 7 days,
	never older than IndiaMART keeps (365 days)."""
	start = (last_fetched - OVERLAP) if last_fetched else (now - FIRST_RUN_LOOKBACK)
	start = max(start, now - MAX_HISTORY)
	end = min(now, start + MAX_WINDOW - datetime.timedelta(minutes=1))
	return start, end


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


def parse_response(body):
	"""(code, records, message). Unknown shapes come back as code None."""
	if not isinstance(body, dict):
		return None, [], "not a JSON object"
	try:
		code = int(body.get("CODE"))
	except (TypeError, ValueError):
		code = None
	records = body.get("RESPONSE") or []
	if isinstance(records, dict):
		records = [records]
	return code, [r for r in records if isinstance(r, dict)], str(body.get("MESSAGE") or "")


# ---------------------------------------------------------------- scheduler + job


def pull():
	"""Scheduler entry (every 10 minutes). Does nothing unless IndiaMART is switched on."""
	if not is_enabled("indiamart"):
		return
	frappe.enqueue(
		"spl_enquiry.integrations.indiamart.run_pull",
		queue="long",
		timeout=1500,
		job_id="spl_enquiry_indiamart_pull",
		deduplicate=True,
	)


def run_pull():
	if not is_enabled("indiamart"):
		return {"skipped": "switched off"}
	cache = frappe.cache
	if cache.get_value(BACKOFF_KEY):
		return {"skipped": "backing off after a 429"}
	last_call = cache.get_value(LAST_CALL_KEY)
	now = now_datetime()
	if last_call and (now - get_datetime(last_call)).total_seconds() < MIN_GAP_SECONDS:
		return {"skipped": "less than 5 minutes since the last call"}

	key = get_secret("indiamart_crm_key")
	if not key:
		return {"skipped": "no CRM key"}

	last_fetched = frappe.db.get_single_value(DOCTYPE, "indiamart_last_fetched")
	start, end = compute_window(get_datetime(last_fetched) if last_fetched else None, now)
	params_shown = {"start_time": fmt(start), "end_time": fmt(end)}  # the key is never logged
	log_name = integration_log.start(LOG_SOURCE, data=params_shown, url=API_URL, request_id=f"{params_shown['start_time']}..{params_shown['end_time']}")
	frappe.db.commit()

	cache.set_value(LAST_CALL_KEY, str(now), expires_in_sec=MIN_GAP_SECONDS)
	try:
		resp = requests.get(API_URL, params={"glusr_crm_key": key, **params_shown}, timeout=HTTP_TIMEOUT)
		body = resp.json()
	except Exception as e:
		integration_log.fail(log_name, error=f"request failed: {type(e).__name__}")
		frappe.db.commit()
		return {"error": "request failed"}

	code, records, message = parse_response(body)
	if code == 429:
		cache.set_value(BACKOFF_KEY, 1, expires_in_sec=BLOCK_BACKOFF_SECONDS)
	if code not in (200, 204):
		integration_log.fail(log_name, error={"CODE": code, "MESSAGE": message, "http_status": resp.status_code})
		if code == 401:
			frappe.log_error(title="spl_enquiry: IndiaMART key rejected or expired", message=message)
		frappe.db.commit()
		return {"error": code, "message": message}

	saved, failed = process_records(records)
	frappe.db.set_single_value(DOCTYPE, "indiamart_last_fetched", end)
	integration_log.complete(log_name, output={"CODE": code, "records": len(records), "saved": saved, "failed": failed})
	frappe.db.commit()
	return {"records": len(records), "saved": saved, "failed": failed, "window": params_shown}


def process_records(records):
	saved = failed = 0
	for rec in records:
		try:
			source, sub_source, ref, data = map_record(rec, _country(rec.get("SENDER_COUNTRY_ISO")))
			create_enquiry(source, ref, data, rec, sub_source=sub_source)
			frappe.db.commit()  # one lead's failure must not roll back the leads before it
			saved += 1
		except Exception:
			failed += 1  # create_enquiry logged it as a Failed Integration Request with the raw lead
	return saved, failed


def _country(iso):
	iso = str(iso or "").strip().lower()
	if not iso:
		return None
	return frappe.db.get_value("Country", {"code": iso}, "name")
