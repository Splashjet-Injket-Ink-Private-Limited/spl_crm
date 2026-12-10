"""IndiaMART Lead Manager Push API -> Enquiry, in real time.

URL to enter in IndiaMART Seller Panel -> Lead Manager -> (three dots) -> Import/Export Leads ->
Push API -> Other:
    https://erp.splashjetink.com/api/method/spl_enquiry.api.indiamart.push?token=<IndiaMART Push Token>

IndiaMART offers no signature, so the token in the URL is the only proof the call is theirs. Use a
long random value and treat the whole URL as a secret.

Responses: 200 {"CODE": 200, "STATUS": "SUCCESS"} once the lead is saved (or was already saved, or
the body holds no lead: retrying would not help, and 48 hours of failures switches push off at
IndiaMART). 403 wrong token, nothing stored. 404 switched off. 500 our save failed: the lead is
kept in a Failed Integration Request and IndiaMART will retry.
"""

import hmac
import json

import frappe
from frappe.rate_limiter import rate_limit
from werkzeug.wrappers import Response

from spl_enquiry.enquiry_service import EnquiryError, create_enquiry
from spl_enquiry.integrations import indiamart as im
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import get_secret, is_enabled

LOG_SOURCE = "IndiaMART"
MAX_BODY_BYTES = 256 * 1024


def token_ok(given, expected):
	if not (given and expected):
		return False
	return hmac.compare_digest(str(given).encode(), str(expected).encode())


def _json(status, body):
	r = Response(json.dumps(body), status=status)
	r.mimetype = "application/json"
	return r


OK = {"CODE": 200, "STATUS": "SUCCESS"}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=300, seconds=60)
def push(**kwargs):
	request = frappe.local.request
	if not is_enabled("indiamart"):
		return _json(404, {"CODE": 404, "STATUS": "not available"})
	if not token_ok(request.args.get("token"), get_secret("indiamart_push_token")):
		return _json(403, {"CODE": 403, "STATUS": "forbidden"})
	if (request.content_length or 0) > MAX_BODY_BYTES:
		return _json(413, {"CODE": 413, "STATUS": "too large"})

	raw = request.get_data()
	try:
		payload = json.loads(raw.decode("utf-8"))
	except (ValueError, UnicodeDecodeError):
		payload = None
	leads = im.extract_leads(payload)

	if not leads:
		# authentic call with nothing usable (e.g. a connection test): keep it, acknowledge it
		name = integration_log.start(LOG_SOURCE, data=payload if payload is not None else raw.decode("utf-8", "replace")[:5000], is_remote_request=True)
		integration_log.fail(name, error="no lead in the push body")
		frappe.db.commit()
		return _json(200, OK)

	failed = False
	for rec in leads:
		try:
			source, sub_source, ref, data = im.map_record(rec, im._country(rec.get("SENDER_COUNTRY_ISO")))
		except Exception:
			name = integration_log.start(LOG_SOURCE, data=rec, is_remote_request=True)
			integration_log.fail(name, error=frappe.get_traceback())
			frappe.db.commit()
			continue
		log_name = integration_log.start(LOG_SOURCE, data=rec, request_id=ref, is_remote_request=True)
		frappe.db.commit()  # the lead is safe in the log before any further work
		try:
			create_enquiry(source, ref, data, rec, sub_source=sub_source, log_name=log_name)
			frappe.db.commit()
		except EnquiryError:
			pass  # a data problem retrying cannot fix; logged as Failed with the lead
		except Exception:
			failed = True  # create_enquiry logged it as Failed with the lead; let IndiaMART retry
	if failed:
		return _json(500, {"CODE": 500, "STATUS": "could not save, will accept a retry"})
	return _json(200, OK)
