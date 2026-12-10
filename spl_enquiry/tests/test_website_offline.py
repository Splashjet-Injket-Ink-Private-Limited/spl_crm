"""Offline tests for the website endpoint: signature, honeypot, mapping, consent, and the request flow
with Frappe mocked. No site, no database."""

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from spl_enquiry.api import website as w

SECRET = "test-secret-value"
NOW = datetime.datetime(2026, 12, 10, 16, 0, 0)
UUID = "3f2b8c1e-9a4d-4e6b-8f1a-2c3d4e5f6a7b"


def body(**kw):
	base = {"submission_id": UUID, "name": "Asha", "phone": "9876543210", "email": "A@X.COM", "consent_response": True}
	base.update(kw)
	return json.dumps(base).encode()


class TestSignature(unittest.TestCase):
	def test_valid_signature(self):
		raw = body()
		self.assertTrue(w.verify_signature(raw, w.sign(raw, SECRET), SECRET))

	def test_bare_hex_accepted(self):
		raw = body()
		self.assertTrue(w.verify_signature(raw, w.sign(raw, SECRET).split("=", 1)[1], SECRET))

	def test_tampered_body_rejected(self):
		raw = body()
		self.assertFalse(w.verify_signature(body(name="Mallory"), w.sign(raw, SECRET), SECRET))

	def test_wrong_secret_missing_header_or_secret_rejected(self):
		raw = body()
		self.assertFalse(w.verify_signature(raw, w.sign(raw, "other"), SECRET))
		self.assertFalse(w.verify_signature(raw, None, SECRET))
		self.assertFalse(w.verify_signature(raw, w.sign(raw, SECRET), None))


class TestMapping(unittest.TestCase):
	def test_maps_fields_and_consent(self):
		ref, data = w.map_payload(
			json.loads(body(product="UV ink", message="hi", page_url="https://s/x", utm_source="google", gclid="G1",
			                visitor_ip="203.0.113.9", visitor_user_agent="Firefox")),
			request_ip="10.0.0.1", request_user_agent="node", now=NOW,
		)
		self.assertEqual(ref, UUID)
		self.assertEqual(data["full_name"], "Asha")
		self.assertEqual(data["product_of_interest"], "UV ink")
		self.assertEqual(data["enquiry_message"], "hi")
		self.assertEqual(data["page_url_enquiry_generated"], "https://s/x")
		self.assertEqual(data["utm_source"], "google")
		self.assertEqual(data["click_id"], "G1")
		self.assertEqual(data["data_consent_to_response"], 1)
		self.assertEqual(data["data_consent_to_market"], 0)
		self.assertEqual(data["consent_date_time"], NOW)
		self.assertEqual(data["consent_ip_address"], "203.0.113.9")  # the visitor, not the relay server
		self.assertEqual(data["consent_user_agent"], "Firefox")

	def test_falls_back_to_request_ip_and_rejects_bad_ip(self):
		_, data = w.map_payload(json.loads(body(visitor_ip="not-an-ip")), request_ip="198.51.100.7", now=NOW)
		self.assertEqual(data["consent_ip_address"], "198.51.100.7")

	def test_no_consent_no_consent_fields(self):
		_, data = w.map_payload(json.loads(body(consent_response=False)), now=NOW)
		self.assertNotIn("consent_date_time", data)
		self.assertEqual(data["data_consent_to_response"], 0)

	def test_requires_uuid_and_contact(self):
		with self.assertRaises(w.BadRequest):
			w.map_payload(json.loads(body(submission_id="123")), now=NOW)
		with self.assertRaises(w.BadRequest):
			w.map_payload(json.loads(body(phone="", email="")), now=NOW)
		with self.assertRaises(w.BadRequest):
			w.map_payload(["not", "a", "dict"], now=NOW)

	def test_unknown_fields_are_not_mapped(self):
		_, data = w.map_payload(json.loads(body(status="Junk Enquiry", lead="X", match_status="New")), now=NOW)
		for f in ("status", "lead", "match_status"):
			self.assertNotIn(f, data)

	def test_long_text_is_capped(self):
		_, data = w.map_payload(json.loads(body(message="x" * 20000, city="y" * 5000)), now=NOW)
		self.assertEqual(len(data["enquiry_message"]), w.MAX_MESSAGE)
		self.assertEqual(len(data["city"]), w.MAX_TEXT)

	def test_honeypot(self):
		self.assertTrue(w.is_honeypot({"website": "http://spam"}))
		self.assertFalse(w.is_honeypot({"website": "  "}))


class TestEndpoint(unittest.TestCase):
	"""submit() with Frappe mocked; rate_limit is bypassed because frappe.request is None offline."""

	def call(self, raw, sig=None, enabled=True, secret=SECRET, create=None):
		headers = {"X-SPL-Signature": sig if sig is not None else w.sign(raw, SECRET), "User-Agent": "relay"}
		request = SimpleNamespace(content_length=len(raw), get_data=lambda: raw, headers=headers)
		local = SimpleNamespace(request=request, request_ip="10.0.0.1")
		with mock.patch.object(frappe, "local", local), \
			mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(w, "is_enabled", return_value=enabled), \
			mock.patch.object(w, "get_secret", return_value=secret), \
			mock.patch.object(w, "now_datetime", return_value=NOW), \
			mock.patch.object(w.integration_log, "start", return_value="IR-1") as start, \
			mock.patch.object(w, "create_enquiry", side_effect=create or (lambda *a, **k: "ENQ-1")) as ce:
			frappe.db.exists.return_value = False
			resp = w.submit()
		return resp.status_code, json.loads(resp.get_data()), ce, start

	def test_ok(self):
		status, out, ce, start = self.call(body())
		self.assertEqual((status, out), (200, {"ok": True}))
		args = ce.call_args
		self.assertEqual(args.args[0], "Website")
		self.assertEqual(args.args[1], UUID)
		self.assertEqual(args.kwargs["log_name"], "IR-1")
		start.assert_called_once()

	def test_switched_off(self):
		status, _out, ce, start = self.call(body(), enabled=False)
		self.assertEqual(status, 404)
		ce.assert_not_called()
		start.assert_not_called()

	def test_bad_signature_not_stored(self):
		status, _out, ce, start = self.call(body(), sig="sha256=00")
		self.assertEqual(status, 403)
		ce.assert_not_called()
		start.assert_not_called()

	def test_no_secret_configured_refuses(self):
		status, *_ = self.call(body(), secret=None)
		self.assertEqual(status, 403)

	def test_honeypot_dropped_quietly(self):
		status, out, ce, start = self.call(body(website="spam"))
		self.assertEqual((status, out), (200, {"ok": True}))
		ce.assert_not_called()
		start.assert_not_called()

	def test_bad_json_and_bad_data(self):
		raw = b"not json"
		self.assertEqual(self.call(raw)[0], 400)
		self.assertEqual(self.call(body(submission_id="x"))[0], 400)

	def test_too_large(self):
		raw = body(message="x" * (w.MAX_BODY_BYTES + 10))
		self.assertEqual(self.call(raw)[0], 413)

	def test_save_failure_returns_500_after_logging(self):
		def boom(*a, **k):
			raise RuntimeError("db down")

		status, out, _ce, start = self.call(body(), create=boom)
		self.assertEqual(status, 500)
		self.assertFalse(out["ok"])
		start.assert_called_once()  # payload was logged before the failure


if __name__ == "__main__":
	unittest.main()
