"""Website / landing-page form -> Enquiry.

POST /api/method/spl_enquiry.api.website.submit
    Header  X-SPL-Signature: sha256=<hex HMAC-SHA256 of the raw request body, key = website_secret>
    Body    JSON (see docs/WEBSITE_FORM.md)

The secret lives on the website's SERVER, never in browser JavaScript: the browser posts to the
website's own backend, which signs the exact bytes and forwards them here, passing the visitor's IP
and user agent in the body so consent is recorded against the visitor, not the web server.

Responses (JSON): 200 {"ok": true}  | 400 bad request | 403 bad signature | 404 source switched off
| 413 too large | 429 rate limit (Frappe) | 500 saved to the log, not to Enquiry.
An unsigned or badly signed request is refused and NOT stored. A filled honeypot gets a normal 200
and is dropped. Re-sending the same submission_id never creates a second Enquiry.
"""

import hashlib
import hmac
import ipaddress
import json
import re

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import now_datetime
from werkzeug.wrappers import Response

from spl_enquiry.enquiry_service import EnquiryError, create_enquiry
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import get_secret, is_enabled

SOURCE = "Website"
SIGNATURE_HEADER = "X-SPL-Signature"
MAX_BODY_BYTES = 64 * 1024
HONEYPOT_FIELDS = ("website", "hp_field")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# form field -> Enquiry field (values are copied as text; length-capped)
TEXT_MAP = {
	"name": "full_name",
	"business_name": "business_name",
	"email": "email",
	"phone": "phone",
	"whatsapp": "whatsapp_no",
	"city": "city",
	"state": "state",
	"pincode": "pincode",
	"country": "country",
	"product": "product_of_interest",
	"message": "enquiry_message",
	"page_url": "page_url_enquiry_generated",
	"landing_page": "landing_page",
	"utm_source": "utm_source",
	"utm_campaign": "utm_campaign",
	"utm_content": "utm_content",
	"utm_term": "utm_term",
}
MAX_TEXT = 2000
MAX_MESSAGE = 10000


class BadRequest(Exception):
	pass


# ---------------------------------------------------------------- pure helpers (tested offline)


def sign(raw_body, secret):
	return "sha256=" + hmac.new(_b(secret), _b(raw_body), hashlib.sha256).hexdigest()


def verify_signature(raw_body, header_value, secret):
	"""Constant-time check of 'sha256=<hex>' (a bare hex digest is accepted too)."""
	if not (raw_body is not None and header_value and secret):
		return False
	value = header_value.strip()
	if not value.lower().startswith("sha256="):
		value = "sha256=" + value
	return hmac.compare_digest(value.lower(), sign(raw_body, secret))


def is_honeypot(payload):
	return any(str(payload.get(f) or "").strip() for f in HONEYPOT_FIELDS)


def _truthy(v):
	return str(v).strip().lower() in ("1", "true", "yes", "on", "y")


def _ip_or_none(value):
	try:
		return str(ipaddress.ip_address(str(value).strip()))
	except ValueError:
		return None


def map_payload(payload, request_ip=None, request_user_agent=None, now=None):
	"""(submission_id, Enquiry field values). Raises BadRequest for an unusable submission."""
	if not isinstance(payload, dict):
		raise BadRequest("body must be a JSON object")
	ref = str(payload.get("submission_id") or "").strip()
	if not UUID_RE.match(ref):
		raise BadRequest("submission_id must be a UUID")

	data = {}
	for src, dst in TEXT_MAP.items():
		v = payload.get(src)
		if v not in (None, ""):
			data[dst] = str(v).strip()[: MAX_MESSAGE if src == "message" else MAX_TEXT]
	if not (data.get("phone") or data.get("email") or data.get("whatsapp_no")):
		raise BadRequest("phone or email is required")

	click = payload.get("gclid") or payload.get("fbclid")
	if click:
		data["click_id"] = str(click).strip()[:MAX_TEXT]

	consent_response = _truthy(payload.get("consent_response"))
	consent_marketing = _truthy(payload.get("consent_marketing"))
	data["data_consent_to_response"] = 1 if consent_response else 0
	data["data_consent_to_market"] = 1 if consent_marketing else 0
	if consent_response or consent_marketing:
		data["consent_date_time"] = now
		data["consent_ip_address"] = _ip_or_none(payload.get("visitor_ip")) or _ip_or_none(request_ip)
		data["consent_user_agent"] = str(payload.get("visitor_user_agent") or request_user_agent or "")[:MAX_TEXT] or None
		data["consent_proof"] = f"Website form {data.get('page_url_enquiry_generated') or ''} submission {ref}".strip()
	return ref, data


def _b(v):
	return v if isinstance(v, (bytes, bytearray)) else str(v).encode()


# ---------------------------------------------------------------- endpoint


def _json(status, body):
	r = Response(json.dumps(body), status=status)
	r.mimetype = "application/json"
	return r


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=120, seconds=60)
def submit():
	request = frappe.local.request
	if not is_enabled("website"):
		return _json(404, {"ok": False, "error": "not available"})
	if (request.content_length or 0) > MAX_BODY_BYTES:
		return _json(413, {"ok": False, "error": "too large"})

	raw = request.get_data()
	if not verify_signature(raw, request.headers.get(SIGNATURE_HEADER), get_secret("website_secret")):
		return _json(403, {"ok": False, "error": "bad signature"})

	try:
		payload = json.loads(raw.decode("utf-8"))
	except (ValueError, UnicodeDecodeError):
		return _json(400, {"ok": False, "error": "body must be JSON"})
	if isinstance(payload, dict) and is_honeypot(payload):
		return _json(200, {"ok": True})

	try:
		ref, data = map_payload(
			payload,
			request_ip=frappe.local.request_ip,
			request_user_agent=request.headers.get("User-Agent"),
			now=now_datetime(),
		)
	except BadRequest as e:
		return _json(400, {"ok": False, "error": str(e)})

	medium = payload.get("utm_medium")
	if medium and frappe.db.exists("UTM Medium", str(medium).strip()):
		data["enquiry_medium"] = str(medium).strip()

	log_name = integration_log.start(
		SOURCE, data=payload, request_headers={"User-Agent": request.headers.get("User-Agent")}, request_id=ref, is_remote_request=True
	)
	frappe.db.commit()  # the payload is safe in the log before any further work
	try:
		create_enquiry(SOURCE, ref, data, payload, log_name=log_name)
	except EnquiryError as e:
		return _json(400, {"ok": False, "error": str(e)})
	except Exception:
		# create_enquiry already marked the log Failed with the traceback; the payload is kept there
		return _json(500, {"ok": False, "error": "could not save, logged for retry"})
	return _json(200, {"ok": True})
