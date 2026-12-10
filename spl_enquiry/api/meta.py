"""Meta Lead Ads webhook (Facebook and Instagram lead forms).

URL to enter in the Meta App Dashboard -> Webhooks -> Page -> field "leadgen":
    https://erp.splashjetink.com/api/method/spl_enquiry.api.meta.webhook

GET  verification: Meta sends hub.mode=subscribe, hub.verify_token, hub.challenge. If the token
     matches "Meta Verify Token" in Enquiry Integration Settings, the challenge is returned as
     plain text; otherwise 403.
POST lead notification: the X-Hub-Signature-256 header ("sha256=<hex>", HMAC-SHA256 of the raw
     body with the App Secret) is checked first; a bad or missing signature gets 403 and nothing
     is stored. The body is kept in an Integration Request, one background job per lead id is
     queued, and 200 is returned at once. The job reads the lead from the Graph API
     (spl_enquiry.integrations.meta.fetch_lead).

Switched off -> 404 for both. Meta retries failed deliveries for up to 36 hours, and the same lead
id never creates a second Enquiry.
"""

import hashlib
import hmac
import json
import re

import frappe
from frappe.rate_limiter import rate_limit
from werkzeug.wrappers import Response

from spl_enquiry.integrations import meta as meta_leads
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import get_secret, is_enabled

SIGNATURE_HEADER = "X-Hub-Signature-256"
MAX_BODY_BYTES = 1024 * 1024  # Meta may batch up to 1000 updates in one call
CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,128}$")


def sign(raw_body, secret):
	return "sha256=" + hmac.new(_b(secret), _b(raw_body), hashlib.sha256).hexdigest()


def verify_signature(raw_body, header_value, secret):
	if not (raw_body is not None and header_value and secret):
		return False
	return hmac.compare_digest(header_value.strip().lower(), sign(raw_body, secret))


def verify_subscription(args, verify_token):
	"""The challenge to echo back, or None if this is not a valid Meta verification request."""
	mode = args.get("hub.mode")
	token = args.get("hub.verify_token") or ""
	challenge = str(args.get("hub.challenge") or "")
	if mode != "subscribe" or not verify_token or not CHALLENGE_RE.match(challenge):
		return None
	if not hmac.compare_digest(_b(token), _b(verify_token)):
		return None
	return challenge


def _b(v):
	return v if isinstance(v, (bytes, bytearray)) else str(v).encode()


def _resp(status, text, mimetype="text/plain"):
	r = Response(text, status=status)
	r.mimetype = mimetype
	return r


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
@rate_limit(limit=600, seconds=60)
def webhook(**kwargs):
	request = frappe.local.request
	if not is_enabled("meta"):
		return _resp(404, "not available")

	if request.method == "GET":
		challenge = verify_subscription(request.args, get_secret("meta_verify_token"))
		return _resp(200, challenge) if challenge else _resp(403, "forbidden")

	if (request.content_length or 0) > MAX_BODY_BYTES:
		return _resp(413, "too large")
	raw = request.get_data()
	if not verify_signature(raw, request.headers.get(SIGNATURE_HEADER), get_secret("meta_app_secret")):
		return _resp(403, "bad signature")
	try:
		payload = json.loads(raw.decode("utf-8"))
	except (ValueError, UnicodeDecodeError):
		return _resp(400, "body must be JSON")

	leads = meta_leads.leadgen_changes(payload)
	log_name = integration_log.start(
		"Meta Webhook", data=payload, request_id=",".join(v["leadgen_id"] for v in leads)[:140] or None, is_remote_request=True
	)
	frappe.db.commit()  # the notification is safe in the log before anything else
	try:
		for value in leads:
			meta_leads.enqueue_fetch(value)
	except Exception:
		integration_log.fail(log_name, error=frappe.get_traceback())
		frappe.db.commit()
		return _resp(500, "could not queue, Meta will retry")
	integration_log.complete(log_name, output={"leads_queued": [v["leadgen_id"] for v in leads]})
	frappe.db.commit()
	return _resp(200, "EVENT_RECEIVED")
