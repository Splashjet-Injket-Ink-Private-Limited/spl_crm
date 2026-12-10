"""Log every inbound and outbound integration call in Frappe's built-in Integration Request doctype.

Status flow: Queued -> Completed | Failed. Secrets are masked before anything is stored
(see redact.py). Logging must never break the caller: a failure to log is written to the
Error Log and swallowed. Frappe clears Integration Requests older than 90 days by default.
"""

import json

import frappe

from spl_enquiry.utils.redact import redact

SERVICE_PREFIX = "SPL Enquiry"


def _as_text(value):
	if value is None:
		return None
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			return value
	return json.dumps(redact(value), indent=1, default=str)


def start(source, data=None, request_headers=None, request_id=None, is_remote_request=False, url=None):
	"""Create a Queued Integration Request and return its name, or None if logging failed."""
	try:
		doc = frappe.get_doc(
			{
				"doctype": "Integration Request",
				"integration_request_service": f"{SERVICE_PREFIX}: {source}",
				"status": "Queued",
				"is_remote_request": 1 if is_remote_request else 0,
				"request_id": request_id,
				"url": url,
				"data": _as_text(data),
				"request_headers": _as_text(request_headers),
			}
		).insert(ignore_permissions=True)
		return doc.name
	except Exception:
		frappe.log_error(title="spl_enquiry: could not create Integration Request")
		return None


def complete(name, output=None, reference_doctype=None, reference_docname=None):
	_finish(name, "Completed", output=output, reference_doctype=reference_doctype, reference_docname=reference_docname)


def fail(name, error=None, reference_doctype=None, reference_docname=None):
	_finish(name, "Failed", error=error, reference_doctype=reference_doctype, reference_docname=reference_docname)


def _finish(name, status, output=None, error=None, reference_doctype=None, reference_docname=None):
	if not name:
		return
	values = {"status": status}
	if output is not None:
		values["output"] = _as_text(output)
	if error is not None:
		values["error"] = error if isinstance(error, str) else _as_text(error)
	if reference_doctype and reference_docname:
		values["reference_doctype"] = reference_doctype
		values["reference_docname"] = reference_docname
	try:
		frappe.db.set_value("Integration Request", name, values, update_modified=True)
	except Exception:
		frappe.log_error(title="spl_enquiry: could not update Integration Request")
