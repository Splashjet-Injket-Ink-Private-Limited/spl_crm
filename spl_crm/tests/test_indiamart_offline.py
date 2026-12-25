"""Offline tests for the IndiaMART Push API: mapping, body shapes, token check and the request flow
with Frappe mocked. No site, no database, no network."""

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from spl_crm.api import indiamart as api
from spl_crm.integrations import indiamart as im

SAMPLE = {
	"UNIQUE_QUERY_ID": "2797456213",
	"QUERY_TYPE": "W",
	"QUERY_TIME": "2026-12-10 11:17:14",
	"SENDER_NAME": "Ravi Kumar",
	"SENDER_MOBILE": "+91-9999999999",
	"SENDER_EMAIL": "ravi@example.com",
	"SUBJECT": "Requirement for UV Ink",
	"SENDER_COMPANY": "Ravi Prints",
	"SENDER_ADDRESS": "12 MG Road",
	"SENDER_CITY": "Pune",
	"SENDER_STATE": "Maharashtra",
	"SENDER_PINCODE": "411001",
	"SENDER_COUNTRY_ISO": "IN",
	"SENDER_MOBILE_ALT": "",
	"SENDER_PHONE": "020-22222222",
	"SENDER_EMAIL_ALT": "",
	"QUERY_PRODUCT_NAME": "UV Curable Ink",
	"QUERY_MESSAGE": "Need 20 litres.\nPlease quote.",
	"QUERY_MCAT_NAME": "Printing Ink",
	"CALL_DURATION": "",
	"RECEIVER_MOBILE": "+91-8888888888",
}


class TestMapping(unittest.TestCase):
	def test_query_types(self):
		self.assertEqual(im.source_for("W"), ("Indiamart-Enquiry", "Direct Enquiry"))
		self.assertEqual(im.source_for("B"), ("Indiamart-Buy Leads", "BuyLead"))
		self.assertEqual(im.source_for("P"), ("Indiamart-Enquiry", "Call"))
		self.assertEqual(im.source_for("wa"), ("Indiamart-Enquiry", "WhatsApp"))
		self.assertEqual(im.source_for("BIZ"), ("Indiamart-Enquiry", "Catalog View"))
		self.assertEqual(im.source_for("ZZ"), ("Indiamart-Enquiry", "Other"))

	def test_maps_a_lead(self):
		source, sub, ref, d = im.map_record(SAMPLE, "India")
		self.assertEqual((source, sub, ref), ("Indiamart-Enquiry", "Direct Enquiry", "2797456213"))
		self.assertEqual(d["full_name"], "Ravi Kumar")
		self.assertEqual(d["business_name"], "Ravi Prints")
		self.assertEqual(d["phone"], "+91-9999999999")  # normalised later by create_enquiry
		self.assertEqual(d["alt_phone"], "020-22222222")  # landline used when no alt mobile
		self.assertEqual(d["country"], "India")
		self.assertEqual(d["pincode"], "411001")
		self.assertEqual(d["product_of_interest"], "UV Curable Ink")
		self.assertEqual(d["product_vertical"], "Printing Ink")
		self.assertEqual(d["subject"], "Requirement for UV Ink")
		self.assertTrue(d["enquiry_message"].startswith("Requirement for UV Ink\n\nNeed 20 litres."))
		self.assertEqual(d["emailphone_number_enquiry_received"], "+91-8888888888")
		self.assertEqual(d["enquiry_datetime"], datetime.datetime(2026, 12, 10, 11, 17, 14))
		self.assertNotIn("alt_email", d)  # empty values dropped

	def test_default_buyer_name_is_blank(self):
		_s, _ss, _r, d = im.map_record({**SAMPLE, "SENDER_NAME": "IndiaMART Buyer"})
		self.assertNotIn("full_name", d)

	def test_country_falls_back_to_iso(self):
		_s, _ss, _r, d = im.map_record(SAMPLE, None)
		self.assertEqual(d["country"], "IN")

	def test_extract_leads_shapes(self):
		self.assertEqual(im.extract_leads({"CODE": 200, "STATUS": "SUCCESS", "RESPONSE": SAMPLE}), [SAMPLE])
		envelope = {"method": "POST", "json": True, "headers": {}, "Url": "x", "timeout": 10000, "body": {"CODE": 200, "RESPONSE": SAMPLE}}
		self.assertEqual(im.extract_leads(envelope), [SAMPLE])
		self.assertEqual(im.extract_leads({"RESPONSE": [SAMPLE, "junk"]}), [SAMPLE])
		self.assertEqual(im.extract_leads({"CODE": 200}), [])
		self.assertEqual(im.extract_leads("junk"), [])
		self.assertEqual(im.extract_leads(None), [])


TOKEN = "t" * 40


class TestPushEndpoint(unittest.TestCase):
	def call(self, body=None, token=TOKEN, enabled=True, create=None, raw=None):
		raw = raw if raw is not None else json.dumps(body if body is not None else {"CODE": 200, "STATUS": "SUCCESS", "RESPONSE": SAMPLE}).encode()
		request = SimpleNamespace(args={"token": token} if token else {}, content_length=len(raw), get_data=lambda: raw)
		with mock.patch.object(frappe, "local", SimpleNamespace(request=request)), \
			mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(api, "is_enabled", return_value=enabled), \
			mock.patch.object(api, "get_secret", return_value=TOKEN), \
			mock.patch.object(api.im, "_country", return_value="India"), \
			mock.patch.object(api.integration_log, "start", return_value="IR-1") as start, \
			mock.patch.object(api.integration_log, "fail") as fail, \
			mock.patch.object(api, "create_enquiry", side_effect=create or (lambda *a, **k: "ENQ-1")) as ce:
			resp = api.push()
		return resp.status_code, json.loads(resp.get_data()), ce, start, fail

	def test_saves_lead(self):
		status, out, ce, start, _f = self.call()
		self.assertEqual((status, out), (200, {"CODE": 200, "STATUS": "SUCCESS"}))
		args = ce.call_args
		self.assertEqual(args.args[:2], ("Indiamart-Enquiry", "2797456213"))
		self.assertEqual(args.args[2]["country"], "India")
		self.assertEqual(args.kwargs, {"sub_source": "Direct Enquiry", "log_name": "IR-1"})
		start.assert_called_once()

	def test_envelope_shape(self):
		status, _o, ce, _s, _f = self.call(body={"method": "POST", "body": {"CODE": 200, "RESPONSE": {**SAMPLE, "QUERY_TYPE": "B"}}})
		self.assertEqual(status, 200)
		self.assertEqual(ce.call_args.args[0], "Indiamart-Buy Leads")

	def test_wrong_or_missing_token_not_stored(self):
		for token in ("wrong", None):
			status, _o, ce, start, _f = self.call(token=token)
			self.assertEqual(status, 403)
			ce.assert_not_called()
			start.assert_not_called()

	def test_switched_off(self):
		status, _o, ce, _s, _f = self.call(enabled=False)
		self.assertEqual(status, 404)
		ce.assert_not_called()

	def test_no_lead_is_logged_and_acknowledged(self):
		for raw in (b"not json", json.dumps({"CODE": 200}).encode()):
			status, _o, ce, start, fail = self.call(raw=raw)
			self.assertEqual(status, 200)
			ce.assert_not_called()
			start.assert_called_once()
			fail.assert_called_once()

	def test_save_failure_asks_for_retry(self):
		def boom(*a, **k):
			raise RuntimeError("db down")

		status, _o, _ce, _s, _f = self.call(create=boom)
		self.assertEqual(status, 500)

	def test_data_error_is_not_retried(self):
		def bad(*a, **k):
			raise api.EnquiryError("unknown source")

		status, _o, _ce, _s, _f = self.call(create=bad)
		self.assertEqual(status, 200)

	def test_token_compare(self):
		self.assertTrue(api.token_ok(TOKEN, TOKEN))
		self.assertFalse(api.token_ok("", TOKEN))
		self.assertFalse(api.token_ok(TOKEN, None))


class TestNoPolling(unittest.TestCase):
	def test_no_scheduled_jobs(self):
		"""The enquiry integrations are push-only: nothing of theirs is scheduled. The one scheduled job allowed is the
		Email Campaign sender (it paces outgoing campaign emails; it reads no external source)."""
		from spl_crm import hooks

		events = getattr(hooks, "scheduler_events", None) or {}
		jobs = [job for group in events.values() for v in (group.values() if isinstance(group, dict) else [group]) for job in v]
		self.assertEqual(jobs, ["spl_crm.email_campaign.engine.tick"])
		self.assertFalse([j for j in jobs if ".integrations." in j or ".api." in j])


if __name__ == "__main__":
	unittest.main()
