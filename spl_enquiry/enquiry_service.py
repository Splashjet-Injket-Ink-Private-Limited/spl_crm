"""The one way every channel (website, IndiaMART, Meta, Google Ads) saves an incoming enquiry.

create_enquiry(source, ref_id, data, raw, sub_source=None, log_name=None) -> Enquiry name

- Idempotent on (source, source_reference_id): a retry of the same webhook or an overlapping
  IndiaMART window returns the existing Enquiry and creates nothing. source_reference_id has no
  unique index in the database (the field is not ours to change), so a MariaDB named lock makes
  the check-then-insert safe across workers.
- Matching only TAGS the enquiry (match_status, lead, matched_contact, matched_customer,
  matched_by). It never blocks the save and never creates a Customer, Lead or Contact.
- The raw payload is kept (secrets masked) on the Enquiry and in an Integration Request. On any
  failure the Integration Request is marked Failed with the error, so the payload is never lost.

Commits: this is meant for webhooks and background jobs. It commits the Integration Request
before doing any work, and after a failure, so the log survives the rollback.
"""

import hashlib
import json
from contextlib import contextmanager

import frappe
from frappe.utils import get_datetime, getdate, now_datetime

from spl_enquiry import matching
from spl_enquiry.utils import integration_log
from spl_enquiry.utils.redact import redact
from spl_enquiry.utils.settings import repeat_window_days

DOCTYPE = "Enquiry"
LOCK_TIMEOUT_SECONDS = 10

# Fields only this service sets. A channel's `data` can never set them.
PROTECTED_FIELDS = frozenset(
	{
		"name",
		"naming_series",
		"status",
		"source",
		"sub_source",
		"source_reference_id",
		"match_status",
		"matched_by",
		"matched_contact",
		"matched_customer",
		"lead",
		"synced_on",
		"sync_error",
		"raw_payload",
		"docstatus",
		"doctype",
		"owner",
		"creation",
		"modified",
		"modified_by",
		"idx",
	}
)


class EnquiryError(Exception):
	"""A caller mistake (unknown source and similar). Not retried."""


# ---------------------------------------------------------------- pure helpers (tested offline)


def select_options(meta_field):
	return [o.strip() for o in (meta_field.options or "").split("\n") if o.strip()] if meta_field else []


def filter_fields(data, valid_fieldnames):
	"""Keep only real, non-protected Enquiry fields with a value. Everything else stays in raw_payload."""
	return {
		k: v
		for k, v in (data or {}).items()
		if k in valid_fieldnames and k not in PROTECTED_FIELDS and v not in (None, "")
	}


def normalise_contact_fields(values, normalize, country_code="91", national_length=10):
	"""Phones to splinh's "+<digits>" key when possible (else as typed, trimmed); emails lower-case."""
	out = dict(values)
	for f in matching.PHONE_FIELDS:
		if out.get(f):
			raw = str(out[f]).strip()
			out[f] = matching.phone_key(raw, normalize, country_code, national_length) or raw
	for f in matching.EMAIL_FIELDS:
		if out.get(f):
			out[f] = str(out[f]).strip().lower()
	return out


def lock_name(source, ref_id):
	# MariaDB lock names are limited to 64 characters
	return "spl_enquiry:" + hashlib.sha1(f"{source}|{ref_id}".encode()).hexdigest()[:40]


def payload_text(raw):
	if raw is None:
		return None
	if isinstance(raw, (bytes, bytearray)):
		raw = raw.decode("utf-8", "replace")
	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			return raw
	return json.dumps(redact(raw), indent=1, default=str, ensure_ascii=False)


# ---------------------------------------------------------------- service


def create_enquiry(source, ref_id, data, raw, sub_source=None, log_name=None):
	"""Save one incoming enquiry and return its name. See the module docstring."""
	ref_id = str(ref_id).strip() if ref_id not in (None, "") else None
	if not log_name:
		log_name = integration_log.start(source, data=raw, request_id=ref_id)
		frappe.db.commit()

	try:
		meta = frappe.get_meta(DOCTYPE)
		_check_option(meta, "source", source, required=True)
		sub_source = sub_source if _check_option(meta, "sub_source", sub_source) else None

		with _ref_lock(source, ref_id):
			existing = _existing(source, ref_id)
			if existing:
				integration_log.complete(
					log_name, output={"enquiry": existing, "duplicate": True}, reference_doctype=DOCTYPE, reference_docname=existing
				)
				return existing

			doc = _build(meta, source, ref_id, data, raw, sub_source)
			_tag(doc)
			doc.insert(ignore_permissions=True)

		integration_log.complete(
			log_name,
			output={"enquiry": doc.name, "match_status": doc.get("match_status")},
			reference_doctype=DOCTYPE,
			reference_docname=doc.name,
		)
		return doc.name
	except Exception:
		frappe.db.rollback()
		integration_log.fail(log_name, error=frappe.get_traceback())
		frappe.db.commit()
		raise


def _check_option(meta, fieldname, value, required=False):
	if not value:
		if required:
			raise EnquiryError(f"Enquiry {fieldname} is required")
		return False
	options = select_options(meta.get_field(fieldname))
	if value not in options:
		if required:
			raise EnquiryError(f"'{value}' is not an Enquiry {fieldname} option")
		return False
	return True


@contextmanager
def _ref_lock(source, ref_id):
	if not ref_id:
		yield
		return
	name = lock_name(source, ref_id)
	got = frappe.db.sql("SELECT GET_LOCK(%s, %s)", (name, LOCK_TIMEOUT_SECONDS))[0][0]
	if got != 1:
		raise frappe.QueryTimeoutError(f"Could not lock {source} {ref_id}")
	try:
		yield
	finally:
		frappe.db.sql("SELECT RELEASE_LOCK(%s)", (name,))


def _existing(source, ref_id):
	if not ref_id:
		return None
	return frappe.db.get_value(DOCTYPE, {"source": source, "source_reference_id": ref_id}, "name", order_by="creation asc")


def _build(meta, source, ref_id, data, raw, sub_source):
	valid = {df.fieldname for df in meta.fields}
	values = filter_fields(data, valid)

	from splinh.custom.phone_normalize import normalize_phone_key

	country_code, national_length = matching._conf()
	values = normalise_contact_fields(values, normalize_phone_key, country_code, national_length)

	at = get_datetime(values.get("enquiry_datetime")) if values.get("enquiry_datetime") else now_datetime()
	values["enquiry_datetime"] = at
	values.setdefault("enquiry_date", getdate(at))

	doc = frappe.new_doc(DOCTYPE)
	doc.update(values)
	doc.source = source
	doc.sub_source = sub_source
	doc.source_reference_id = ref_id
	doc.synced_on = now_datetime()
	doc.raw_payload = payload_text(raw)
	return doc


def _tag(doc):
	"""Set match fields. Any error is recorded on the Enquiry and in the Error Log; never raised."""
	try:
		result = matching.find_existing(
			phones=[doc.get(f) for f in matching.PHONE_FIELDS],
			emails=[doc.get(f) for f in matching.EMAIL_FIELDS],
			repeat_window_days=repeat_window_days(),
		)
		doc.update(matching.tag_values(result))
	except Exception:
		frappe.log_error(title="spl_enquiry: matching failed", reference_doctype=DOCTYPE)
		doc.sync_error = "Matching failed; see Error Log. Enquiry saved untagged."
