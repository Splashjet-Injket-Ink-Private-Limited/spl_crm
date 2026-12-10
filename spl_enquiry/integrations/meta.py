"""Meta (Facebook / Instagram) Lead Ads -> Enquiry.

Real time: Meta calls spl_enquiry.api.meta.webhook within a few minutes of a lead form being
submitted, on Facebook or on Instagram (Instagram lead ads are delivered through the linked
Facebook Page). The webhook only carries the lead's id, so fetch_lead() reads the lead from the
Graph API in a background job and saves it through create_enquiry().

Safety net: every hour sweep() reads the last SWEEP_HOURS of leads from every lead form of the
Page(s) and saves any the webhook missed (leads already saved are skipped without a Graph call
per lead). A System Manager can also bring in older leads (up to 90 days) with backfill().

Graph API (checked against developers.facebook.com, 2026-12-10):
    GET /{version}/{lead_id}?fields=...                  one lead
    GET /{version}/{page_id}/leadgen_forms               the Page's lead forms
    GET /{version}/{form_id}/leads?filtering=[time_created > t]
Latest version on that date: v27.0. The token is only ever sent to graph.facebook.com and is
never written to a log: request errors are logged by type only, Graph errors by code and message.
"""

import datetime
import json
import zoneinfo

import frappe
import requests
from frappe.utils import get_system_timezone

from spl_enquiry.enquiry_service import create_enquiry
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.settings import DOCTYPE, get_secret, is_enabled

GRAPH_HOST = "https://graph.facebook.com"
DEFAULT_GRAPH_VERSION = "v27.0"
HTTP_TIMEOUT = 20
LOG_SOURCE = "Meta Lead Ads"

SOURCE_FACEBOOK = "Facebook Form"
SOURCE_INSTAGRAM = "Instagram Form"
SOURCES = (SOURCE_FACEBOOK, SOURCE_INSTAGRAM)
SUB_SOURCE = "Lead Form"

# Everything useful for "which campaign / ad / form did this lead come from".
LEAD_FIELDS = (
	"id,created_time,field_data,ad_id,ad_name,adset_id,adset_name,campaign_id,campaign_name,"
	"form_id,platform,is_organic,custom_disclaimer_responses"
)
# Only these appear in Meta's own samples; used if Graph refuses one of the fields above.
BASE_LEAD_FIELDS = "id,created_time,field_data,ad_id,form_id"

TOKEN_ERROR_CODE = 190
SWEEP_HOURS = 48  # Meta retries a failed webhook for up to 36 hours
BACKFILL_MAX_DAYS = 90
MAX_TEXT = 2000
MAX_MESSAGE = 10000

# Meta's standard question keys -> Enquiry field. Anything else (custom questions) goes into
# the enquiry message as "Question: answer" lines so nothing the person typed is lost.
STANDARD_FIELDS = {
	"full_name": "full_name",
	"email": "email",
	"work_email": "alt_email",
	"phone_number": "phone",
	"work_phone_number": "alt_phone",
	"whatsapp_number": "whatsapp_no",
	"city": "city",
	"state": "state",
	"province": "state",
	"country": "country",
	"zip_code": "pincode",
	"post_code": "pincode",
	"zip": "pincode",
	"company_name": "business_name",
}
NAME_PARTS = ("first_name", "last_name")


class GraphError(Exception):
	def __init__(self, message, code=None, http_status=None):
		super().__init__(message)
		self.code = code
		self.http_status = http_status

	def public(self):
		return {"error": str(self), "code": self.code, "http_status": self.http_status}


# ---------------------------------------------------------------- pure helpers (tested offline)


def graph_version():
	v = (frappe.db.get_single_value(DOCTYPE, "meta_graph_version") or "").strip()
	return v or DEFAULT_GRAPH_VERSION


def source_for(platform):
	return SOURCE_INSTAGRAM if str(platform or "").strip().lower() in ("ig", "instagram") else SOURCE_FACEBOOK


def parse_created_time(value, tz_name):
	"""Meta time (ISO '2026-12-10T10:20:30+0000' or unix seconds) -> naive datetime in tz_name."""
	if value in (None, ""):
		return None
	try:
		if isinstance(value, (int, float)) or str(value).strip().isdigit():
			dt = datetime.datetime.fromtimestamp(int(value), tz=datetime.UTC)
		else:
			dt = datetime.datetime.strptime(str(value).strip(), "%Y-%m-%dT%H:%M:%S%z")
	except (ValueError, OverflowError, OSError):
		return None
	return dt.astimezone(zoneinfo.ZoneInfo(tz_name)).replace(tzinfo=None)


def _text(values, cap=MAX_TEXT):
	if isinstance(values, (list, tuple)):
		values = ", ".join(str(v).strip() for v in values if str(v).strip())
	return str(values or "").strip()[:cap]


def _label(key):
	return str(key).replace("_", " ").strip().rstrip("?").capitalize()


def map_field_data(field_data):
	"""(Enquiry values, [custom question lines]) from Meta's field_data list."""
	data, extra, parts = {}, [], {}
	for item in field_data or []:
		if not isinstance(item, dict):
			continue
		key = str(item.get("name") or "").strip()
		value = _text(item.get("values"))
		if not key or not value:
			continue
		k = key.lower()
		if k in STANDARD_FIELDS:
			data.setdefault(STANDARD_FIELDS[k], value)
		elif k in NAME_PARTS:
			parts[k] = value
		else:
			extra.append(f"{_label(key)}: {value}")
	if not data.get("full_name") and parts:
		data["full_name"] = " ".join(parts[p] for p in NAME_PARTS if parts.get(p))
	return data, extra


def map_lead(lead, notification=None, tz_name="Asia/Kolkata"):
	"""(source, sub_source, ref_id, Enquiry values) for one lead read from the Graph API."""
	notification = notification or {}
	ref = str(lead.get("id") or notification.get("leadgen_id") or "").strip()
	if not ref:
		raise ValueError("lead has no id")
	source = source_for(lead.get("platform"))
	data, extra = map_field_data(lead.get("field_data"))

	ad_id = lead.get("ad_id") or notification.get("ad_id")
	form_id = lead.get("form_id") or notification.get("form_id")
	for field, value in (
		("ad_id", ad_id),
		("ad_name", lead.get("ad_name")),
		("form_id", form_id),
		("utm_campaign", lead.get("campaign_name") or lead.get("campaign_id")),
		("utm_content", lead.get("adset_name") or lead.get("adset_id")),
	):
		if value not in (None, ""):
			data[field] = _text(value)
	data["utm_source"] = "instagram" if source == SOURCE_INSTAGRAM else "facebook"

	header = []
	if lead.get("campaign_name"):
		header.append(f"Campaign: {_text(lead['campaign_name'])}")
	if lead.get("ad_name"):
		header.append(f"Ad: {_text(lead['ad_name'])}")
	if str(lead.get("is_organic")).lower() in ("true", "1"):
		header.append("Organic lead (not from a paid ad)")
	lines = header + extra
	if lines:
		data["enquiry_message"] = "\n".join(lines)[:MAX_MESSAGE]

	at = parse_created_time(lead.get("created_time") or notification.get("created_time"), tz_name)
	if at:
		data["enquiry_datetime"] = at
	# Submitting a Meta lead form is the person's request to be contacted under the advertiser's
	# privacy policy shown on the form. Marketing consent is NOT assumed.
	data["data_consent_to_response"] = 1
	data["consent_date_time"] = at
	data["consent_proof"] = f"Meta lead form {form_id or ''} lead {ref}".replace("  ", " ")
	return source, SUB_SOURCE, ref, data


def leadgen_changes(payload):
	"""The 'leadgen' change values from a webhook notification body (anything else is ignored)."""
	out = []
	if not isinstance(payload, dict) or payload.get("object") != "page":
		return out
	for entry in payload.get("entry") or []:
		for change in (entry or {}).get("changes") or []:
			if (change or {}).get("field") != "leadgen":
				continue
			value = change.get("value") or {}
			if value.get("leadgen_id") not in (None, ""):
				out.append({k: str(v) for k, v in value.items() if v not in (None, "")})
	return out


def graph_error(resp_json, http_status):
	err = (resp_json or {}).get("error") if isinstance(resp_json, dict) else None
	if not err:
		return GraphError(f"HTTP {http_status}", http_status=http_status)
	return GraphError(str(err.get("message") or "Graph error")[:500], code=err.get("code"), http_status=http_status)


# ---------------------------------------------------------------- Graph calls


def _get(url, params, token):
	try:
		resp = requests.get(url, params={**(params or {}), "access_token": token}, timeout=HTTP_TIMEOUT)
		body = resp.json()
	except Exception as e:
		# the message of a requests error can contain the URL with the token: log the type only
		raise GraphError(f"request failed: {type(e).__name__}") from None
	if resp.status_code != 200 or (isinstance(body, dict) and body.get("error")):
		raise graph_error(body, resp.status_code)
	return body


def _paged(url, params, token, limit_pages=200):
	"""Yield items across Graph pages. The 'next' link carries the token, so only its cursor is used."""
	params = dict(params or {})
	for _ in range(limit_pages):
		body = _get(url, params, token)
		yield from body.get("data") or []
		paging = body.get("paging") or {}
		after = (paging.get("cursors") or {}).get("after")
		if not (after and paging.get("next")):
			return
		params["after"] = after


def get_lead(lead_id, token, version):
	url = f"{GRAPH_HOST}/{version}/{lead_id}"
	try:
		return _get(url, {"fields": LEAD_FIELDS}, token)
	except GraphError as e:
		if e.code == 100 and "field" in str(e).lower():
			return _get(url, {"fields": BASE_LEAD_FIELDS}, token)
		raise


# ---------------------------------------------------------------- jobs


def enqueue_fetch(value):
	frappe.enqueue(
		"spl_enquiry.integrations.meta.fetch_lead",
		queue="default",
		timeout=300,
		job_id=f"spl_enquiry_meta_lead_{value['leadgen_id']}",
		deduplicate=True,
		leadgen_id=value["leadgen_id"],
		notification=value,
	)


def already_saved(lead_id):
	return frappe.db.get_value("Enquiry", {"source": ["in", SOURCES], "source_reference_id": str(lead_id)}, "name")


def fetch_lead(leadgen_id, notification=None):
	"""Background job: read one lead from the Graph API and save it as an Enquiry."""
	if not is_enabled("meta"):
		return {"skipped": "switched off"}
	existing = already_saved(leadgen_id)
	if existing:
		return {"duplicate": existing}

	version = graph_version()
	log_name = integration_log.start(
		LOG_SOURCE, data={"leadgen_id": leadgen_id, "notification": notification}, request_id=str(leadgen_id),
		url=f"{GRAPH_HOST}/{version}/{leadgen_id}",
	)
	frappe.db.commit()
	try:
		lead = get_lead(leadgen_id, get_secret("meta_page_token"), version)
	except GraphError as e:
		_fail(log_name, e)
		return e.public()
	return _save(lead, notification, log_name)


def _save(lead, notification, log_name=None):
	try:
		source, sub_source, ref, data = map_lead(lead, notification, get_system_timezone())
		campaign = lead.get("campaign_name")
		if campaign and frappe.db.exists("Campaign", str(campaign).strip()):
			data["campaign"] = str(campaign).strip()
		name = create_enquiry(source, ref, data, {"lead": lead, "notification": notification}, sub_source=sub_source, log_name=log_name)
		frappe.db.commit()
		return {"enquiry": name}
	except Exception:
		# create_enquiry already marked the Integration Request Failed with the lead kept in it
		frappe.db.rollback()
		if log_name:
			integration_log.fail(log_name, error=frappe.get_traceback())
			frappe.db.commit()
		return {"error": "could not save"}


def _fail(log_name, e):
	integration_log.fail(log_name, error=e.public())
	if e.code == TOKEN_ERROR_CODE:
		frappe.log_error(title="spl_enquiry: Meta token rejected or expired", message=str(e))
	frappe.db.commit()


# ---------------------------------------------------------------- hourly sweep + manual backfill


def sweep():
	"""Scheduler entry (hourly). Does nothing unless Meta Lead Ads is switched on."""
	if not is_enabled("meta"):
		return
	_enqueue_pull(hours=SWEEP_HOURS)


@frappe.whitelist(methods=["POST"])
def backfill(days=7):
	"""Bring in Meta leads from the last `days` days (1-90). System Manager only."""
	frappe.only_for("System Manager")
	if not is_enabled("meta"):
		frappe.throw("Switch on Meta Lead Ads first.")
	days = max(1, min(int(days or 7), BACKFILL_MAX_DAYS))
	_enqueue_pull(hours=days * 24)
	return {"queued": True, "days": days}


def _enqueue_pull(hours):
	frappe.enqueue(
		"spl_enquiry.integrations.meta.run_pull",
		queue="long",
		timeout=3600,
		job_id="spl_enquiry_meta_pull",
		deduplicate=True,
		hours=int(hours),
	)


def page_ids(token, version):
	raw = frappe.db.get_single_value(DOCTYPE, "meta_page_ids") or ""
	configured = [p.strip() for p in raw.replace(",", "\n").split("\n") if p.strip()]
	if configured:
		return configured
	# a Page access token answers /me with the Page itself
	return [str(_get(f"{GRAPH_HOST}/{version}/me", {"fields": "id"}, token)["id"])]


def run_pull(hours=SWEEP_HOURS):
	if not is_enabled("meta"):
		return {"skipped": "switched off"}
	token, version = get_secret("meta_page_token"), graph_version()
	since = int((datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=int(hours))).timestamp())
	summary = {"hours": int(hours), "forms": 0, "leads": 0, "saved": 0, "already_saved": 0, "failed": 0}
	log_name = integration_log.start(LOG_SOURCE, data={"pull_hours": int(hours), "since_unix": since}, request_id=f"pull since {since}")
	frappe.db.commit()
	filtering = json.dumps([{"field": "time_created", "operator": "GREATER_THAN", "value": since}])
	try:
		for page_id in page_ids(token, version):
			for form in _paged(f"{GRAPH_HOST}/{version}/{page_id}/leadgen_forms", {"fields": "id,name,status", "limit": 100}, token):
				summary["forms"] += 1
				params = {"fields": LEAD_FIELDS, "filtering": filtering, "limit": 100}
				for lead in _paged(f"{GRAPH_HOST}/{version}/{form['id']}/leads", params, token):
					summary["leads"] += 1
					if already_saved(lead.get("id")):
						summary["already_saved"] += 1
						continue
					lead.setdefault("form_id", form["id"])
					result = _save(lead, {"form_name": form.get("name"), "pulled": True})
					summary["saved" if "enquiry" in result else "failed"] += 1
	except GraphError as e:
		_fail(log_name, GraphError(f"{e} (stopped after {summary})", code=e.code, http_status=e.http_status))
		return {**summary, **e.public()}
	integration_log.complete(log_name, output=summary)
	frappe.db.commit()
	return summary
