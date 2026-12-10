"""Google Ads lead form webhook -> Enquiry, in real time.

URL and key to enter in Google Ads -> lead form asset -> "Webhook integration (optional)":
    URL  https://erp.splashjetink.com/api/method/spl_enquiry.api.google_ads.webhook
    Key  the "Google Ads Key" from Enquiry Integration Settings

Docs checked 2026-12-10: developers.google.com/google-ads/webhook/docs/implementation
  - Google POSTs one lead as JSON (WebhookLead): lead_id, user_column_data[{column_id, column_name,
    string_value}], api_version, form_id, campaign_id, google_key, is_test, gcl_id, adgroup_id,
    creative_id, asset_group_id, lead_stage, lead_submit_time (ISO-8601, e.g. 2024-09-26T12:30:00Z),
    lead_source. Only IDs are sent: no campaign or ad group names. Unknown fields must be ignored.
  - Authentication is only google_key in the body (no signature, no header).
  - 200 {} = received. 4XX = not retried. 5XX = retried. A lead may arrive more than once.

Responses: 200 {} saved / already saved / test lead (logged, not saved as an Enquiry).
403 wrong key, nothing stored. 404 switched off. 400 not a lead. 500 our save failed: the lead is
kept in a Failed Integration Request and Google retries.
"""

import datetime
import hmac
import json
import zoneinfo

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import get_system_timezone
from werkzeug.wrappers import Response

from spl_enquiry.enquiry_service import EnquiryError, create_enquiry
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import get_secret, is_enabled

SOURCE = "Google Ads Lead Form"
SUB_SOURCE = "Lead Form"
MAX_BODY_BYTES = 64 * 1024
MAX_TEXT = 2000
MAX_MESSAGE = 10000

# Google's standard column_id -> Enquiry field. Every other answer goes into the enquiry message.
STANDARD_COLUMNS = {
	"FULL_NAME": "full_name",
	"EMAIL": "email",
	"PHONE_NUMBER": "phone",
	"WORK_EMAIL": "alt_email",
	"WORK_PHONE": "alt_phone",
	"POSTAL_CODE": "pincode",
	"CITY": "city",
	"REGION": "state",
	"COUNTRY": "country",
	"COMPANY_NAME": "business_name",
	"STREET_ADDRESS": "address",
	"PRODUCT": "product_of_interest",
}
NAME_PARTS = ("FIRST_NAME", "LAST_NAME")
NOT_IN_MESSAGE = {"PHONE_NUMBER_VERIFIED"}


class BadRequest(Exception):
	pass


# ---------------------------------------------------------------- pure helpers (tested offline)


def key_ok(given, expected):
	if not (given and expected):
		return False
	return hmac.compare_digest(str(given).encode(), str(expected).encode())


def is_test(payload):
	return str(payload.get("is_test")).strip().lower() in ("true", "1")


def parse_submit_time(value, tz_name):
	"""'2024-09-26T12:30:00Z' (UTC) -> naive datetime in tz_name; None if missing or unreadable."""
	if not value:
		return None
	try:
		dt = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
	except ValueError:
		return None
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=datetime.UTC)
	return dt.astimezone(zoneinfo.ZoneInfo(tz_name)).replace(tzinfo=None)


def _label(col):
	name = str(col.get("column_name") or "").strip()
	if name:
		return name.rstrip("?:")
	return str(col.get("column_id") or "Answer").replace("_", " ").capitalize()


def map_lead(payload, tz_name="Asia/Kolkata"):
	"""(ref_id, Enquiry values). Raises BadRequest if this is not a usable lead."""
	if not isinstance(payload, dict):
		raise BadRequest("body must be a JSON object")
	ref = str(payload.get("lead_id") or "").strip()
	if not ref:
		raise BadRequest("lead_id is required")

	data, extra, parts = {}, [], {}
	for col in payload.get("user_column_data") or []:
		if not isinstance(col, dict):
			continue
		value = str(col.get("string_value") or "").strip()
		if not value:
			continue
		cid = str(col.get("column_id") or "").strip().upper()
		if cid in STANDARD_COLUMNS:
			data.setdefault(STANDARD_COLUMNS[cid], value[:MAX_TEXT])
		elif cid in NAME_PARTS:
			parts[cid] = value[:MAX_TEXT]
		elif cid not in NOT_IN_MESSAGE:
			extra.append(f"{_label(col)}: {value}")
	if not data.get("full_name") and parts:
		data["full_name"] = " ".join(parts[p] for p in NAME_PARTS if parts.get(p))

	campaign_id = payload.get("campaign_id")
	lines = [f"Google Ads campaign ID: {campaign_id}"] if campaign_id not in (None, "") else []
	lines += extra
	if lines:
		data["enquiry_message"] = "\n".join(lines)[:MAX_MESSAGE]

	for field, value in (
		("utm_campaign", campaign_id),
		("utm_content", payload.get("adgroup_id") or payload.get("asset_group_id")),
		("ad_id", payload.get("creative_id")),
		("form_id", payload.get("form_id")),
		("click_id", payload.get("gcl_id")),
	):
		if value not in (None, ""):
			data[field] = str(value)[:MAX_TEXT]
	data["utm_source"] = "google"

	at = parse_submit_time(payload.get("lead_submit_time"), tz_name)
	if at:
		data["enquiry_datetime"] = at
	# Submitting the lead form is the person's request to be contacted. Marketing consent is not assumed.
	data["data_consent_to_response"] = 1
	data["consent_date_time"] = at
	data["consent_proof"] = f"Google Ads lead form {payload.get('form_id') or ''} lead {ref}".replace("  ", " ")
	return ref, data


# ---------------------------------------------------------------- endpoint


def _json(status, body):
	r = Response(json.dumps(body), status=status)
	r.mimetype = "application/json"
	return r


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=300, seconds=60)
def webhook(**kwargs):
	request = frappe.local.request
	if not is_enabled("google_ads"):
		return _json(404, {"message": "not available"})
	if (request.content_length or 0) > MAX_BODY_BYTES:
		return _json(413, {"message": "too large"})
	try:
		payload = json.loads(request.get_data().decode("utf-8"))
	except (ValueError, UnicodeDecodeError):
		return _json(400, {"message": "body must be JSON"})
	if not isinstance(payload, dict) or not key_ok(payload.get("google_key"), get_secret("google_ads_key")):
		return _json(403, {"message": "wrong key"})

	ref = str(payload.get("lead_id") or "").strip() or None
	log_name = integration_log.start(SOURCE, data=payload, request_id=ref, is_remote_request=True)
	frappe.db.commit()  # the lead is safe in the log before any further work

	if is_test(payload):
		integration_log.complete(log_name, output={"test_lead": True, "saved": False})
		frappe.db.commit()
		return _json(200, {})
	try:
		ref, data = map_lead(payload, get_system_timezone())
	except BadRequest as e:
		integration_log.fail(log_name, error=str(e))
		frappe.db.commit()
		return _json(400, {"message": str(e)})
	try:
		create_enquiry(SOURCE, ref, data, payload, sub_source=SUB_SOURCE, log_name=log_name)
		frappe.db.commit()
	except EnquiryError as e:
		return _json(400, {"message": str(e)})
	except Exception:
		return _json(500, {"message": "could not save, please retry"})
	return _json(200, {})
