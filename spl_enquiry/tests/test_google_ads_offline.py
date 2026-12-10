"""Offline tests for the Google Ads lead form webhook: key check, mapping, test leads and the request
flow with Frappe mocked. No site, no database, no network."""

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from spl_enquiry.api import google_ads as g
from spl_enquiry.utils.redact import redact

KEY = "g-key-1234567890"


def lead(**kw):
	base = {
		"lead_id": "TeSter-123-ABCDEFGHIJKLMNOPQRSTUVWXYZ",
		"api_version": "1.0",
		"form_id": 40000000000,
		"campaign_id": 12345678901,
		"google_key": KEY,
		"is_test": False,
		"gcl_id": "EAIaIQobChMI",
		"adgroup_id": 20000000000,
		"creative_id": 30000000000,
		"lead_submit_time": "2026-12-10T12:30:00Z",
		"lead_source": "LEAD_FORM",
		"user_column_data": [
			{"column_id": "FULL_NAME", "column_name": "Full Name", "string_value": "Neha Shah"},
			{"column_id": "EMAIL", "column_name": "User Email", "string_value": "NEHA@EXAMPLE.COM"},
			{"column_id": "PHONE_NUMBER", "column_name": "User Phone", "string_value": "+919812345678"},
			{"column_id": "PHONE_NUMBER_VERIFIED", "string_value": "true"},
			{"column_id": "CITY", "string_value": "Surat"},
			{"column_id": "REGION", "string_value": "Gujarat"},
			{"column_id": "POSTAL_CODE", "string_value": "395003"},
			{"column_id": "COMPANY_NAME", "string_value": "Shah Prints"},
			{"column_id": "PRODUCT", "column_name": "Which ink?", "string_value": "Sublimation ink"},
			{"column_name": "Monthly quantity?", "string_value": "50 litres"},
			{"column_id": "JOB_TITLE", "string_value": "Owner"},
			{"column_id": "CITY", "string_value": ""},
		],
	}
	base.update(kw)
	return base


class TestMapping(unittest.TestCase):
	def test_maps_lead(self):
		ref, d = g.map_lead(lead(), "Asia/Kolkata")
		self.assertEqual(ref, "TeSter-123-ABCDEFGHIJKLMNOPQRSTUVWXYZ")
		self.assertEqual(d["full_name"], "Neha Shah")
		self.assertEqual(d["email"], "NEHA@EXAMPLE.COM")  # lower-cased later by create_enquiry
		self.assertEqual(d["phone"], "+919812345678")
		self.assertEqual((d["city"], d["state"], d["pincode"]), ("Surat", "Gujarat", "395003"))
		self.assertEqual(d["business_name"], "Shah Prints")
		self.assertEqual(d["product_of_interest"], "Sublimation ink")
		self.assertEqual(d["utm_campaign"], "12345678901")
		self.assertEqual(d["utm_content"], "20000000000")
		self.assertEqual(d["ad_id"], "30000000000")
		self.assertEqual(d["form_id"], "40000000000")
		self.assertEqual(d["click_id"], "EAIaIQobChMI")
		self.assertEqual(d["utm_source"], "google")
		self.assertEqual(d["enquiry_datetime"], datetime.datetime(2026, 12, 10, 18, 0, 0))
		msg = d["enquiry_message"]
		self.assertIn("Google Ads campaign ID: 12345678901", msg)
		self.assertIn("Monthly quantity: 50 litres", msg)
		self.assertIn("Job title: Owner", msg)
		self.assertNotIn("true", msg)  # phone-verified flag is not a question
		self.assertEqual(d["data_consent_to_response"], 1)
		self.assertNotIn("data_consent_to_market", d)

	def test_first_last_name(self):
		cols = [{"column_id": "FIRST_NAME", "string_value": "Neha"}, {"column_id": "LAST_NAME", "string_value": "Shah"}]
		_r, d = g.map_lead(lead(user_column_data=cols), "UTC")
		self.assertEqual(d["full_name"], "Neha Shah")

	def test_performance_max_asset_group(self):
		_r, d = g.map_lead(lead(adgroup_id=None, asset_group_id=555), "UTC")
		self.assertEqual(d["utm_content"], "555")

	def test_requires_lead_id(self):
		with self.assertRaises(g.BadRequest):
			g.map_lead(lead(lead_id=""), "UTC")
		with self.assertRaises(g.BadRequest):
			g.map_lead([], "UTC")

	def test_times_and_flags(self):
		self.assertIsNone(g.parse_submit_time("soon", "UTC"))
		self.assertIsNone(g.parse_submit_time(None, "UTC"))
		self.assertEqual(g.parse_submit_time("2026-12-10T12:30:00+00:00", "UTC"), datetime.datetime(2026, 12, 10, 12, 30))
		self.assertTrue(g.is_test({"is_test": True}))
		self.assertTrue(g.is_test({"is_test": "true"}))
		self.assertFalse(g.is_test({}))
		self.assertTrue(g.key_ok(KEY, KEY))
		self.assertFalse(g.key_ok("x", KEY))
		self.assertFalse(g.key_ok(KEY, None))

	def test_key_is_masked_in_logs(self):
		self.assertNotIn(KEY, json.dumps(redact(lead())))


class TestEndpoint(unittest.TestCase):
	def call(self, body=None, enabled=True, create=None, raw=None):
		raw = raw if raw is not None else json.dumps(body if body is not None else lead()).encode()
		request = SimpleNamespace(content_length=len(raw), get_data=lambda: raw)
		with mock.patch.object(frappe, "local", SimpleNamespace(request=request)), \
			mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(g, "is_enabled", return_value=enabled), \
			mock.patch.object(g, "get_secret", return_value=KEY), \
			mock.patch.object(g, "get_system_timezone", return_value="Asia/Kolkata"), \
			mock.patch.object(g.integration_log, "start", return_value="IR-1") as start, \
			mock.patch.object(g.integration_log, "complete") as complete, \
			mock.patch.object(g.integration_log, "fail"), \
			mock.patch.object(g, "create_enquiry", side_effect=create or (lambda *a, **k: "ENQ-1")) as ce:
			resp = g.webhook()
		return resp.status_code, json.loads(resp.get_data()), ce, start, complete

	def test_saves(self):
		status, out, ce, start, _c = self.call()
		self.assertEqual((status, out), (200, {}))
		args = ce.call_args
		self.assertEqual(args.args[:2], ("Google Ads Lead Form", "TeSter-123-ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
		self.assertEqual(args.kwargs, {"sub_source": "Lead Form", "log_name": "IR-1"})
		start.assert_called_once()

	def test_wrong_or_missing_key_not_stored(self):
		for body in (lead(google_key="nope"), {k: v for k, v in lead().items() if k != "google_key"}):
			status, _o, ce, start, _c = self.call(body=body)
			self.assertEqual(status, 403)
			ce.assert_not_called()
			start.assert_not_called()

	def test_switched_off(self):
		self.assertEqual(self.call(enabled=False)[0], 404)

	def test_test_lead_logged_not_saved(self):
		status, out, ce, start, complete = self.call(body=lead(is_test=True))
		self.assertEqual((status, out), (200, {}))
		ce.assert_not_called()
		start.assert_called_once()
		self.assertTrue(complete.call_args.kwargs["output"]["test_lead"])

	def test_bad_body(self):
		self.assertEqual(self.call(raw=b"nope")[0], 400)
		self.assertEqual(self.call(body=lead(lead_id=""))[0], 400)

	def test_save_failure_is_retryable(self):
		def boom(*a, **k):
			raise RuntimeError("db down")

		self.assertEqual(self.call(create=boom)[0], 500)


if __name__ == "__main__":
	unittest.main()
