"""Offline tests for the IndiaMART pull: window rules, mapping, response handling, rate guards.
No site, no database, no network (Frappe and requests are mocked)."""

import datetime
import unittest
from unittest import mock

import frappe

from spl_enquiry.integrations import indiamart as im

NOW = datetime.datetime(2026, 12, 10, 16, 0, 0)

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


class TestWindow(unittest.TestCase):
	def test_overlaps_previous_end(self):
		start, end = im.compute_window(NOW - datetime.timedelta(minutes=10), NOW)
		self.assertEqual(start, NOW - datetime.timedelta(minutes=20))
		self.assertEqual(end, NOW)

	def test_first_run_looks_back_one_day(self):
		start, end = im.compute_window(None, NOW)
		self.assertEqual(start, NOW - datetime.timedelta(days=1))
		self.assertEqual(end, NOW)

	def test_long_outage_caught_up_in_7_day_windows(self):
		start, end = im.compute_window(NOW - datetime.timedelta(days=30), NOW)
		self.assertLess(end - start, datetime.timedelta(days=7))
		self.assertLess(end, NOW)

	def test_never_older_than_365_days(self):
		start, _ = im.compute_window(NOW - datetime.timedelta(days=900), NOW)
		self.assertGreaterEqual(start, NOW - datetime.timedelta(days=365))

	def test_time_format_matches_docs_example(self):
		self.assertEqual(im.fmt(datetime.datetime(2022, 1, 1, 9, 0, 0)), "01-Jan-202209:00:00")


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

	def test_parse_response_shapes(self):
		self.assertEqual(im.parse_response({"CODE": 200, "RESPONSE": [SAMPLE]})[:2], (200, [SAMPLE]))
		self.assertEqual(im.parse_response({"CODE": "204", "RESPONSE": []})[:2], (204, []))
		self.assertEqual(im.parse_response({"CODE": 200, "RESPONSE": SAMPLE})[1], [SAMPLE])
		self.assertEqual(im.parse_response("junk")[0], None)


class FakeCache:
	def __init__(self):
		self.d = {}

	def get_value(self, k):
		return self.d.get(k)

	def set_value(self, k, v, expires_in_sec=None):
		self.d[k] = v


class TestRunPull(unittest.TestCase):
	def run_pull(self, body=None, http_error=None, enabled=True, key="KEY-123", last_fetched=None, cache=None):
		cache = cache or FakeCache()
		resp = mock.Mock(status_code=200)
		resp.json.return_value = body
		db = mock.MagicMock()
		db.get_single_value.return_value = last_fetched
		db.get_value.return_value = "India"
		get = mock.Mock(side_effect=http_error) if http_error else mock.Mock(return_value=resp)
		with mock.patch.object(frappe, "cache", cache), \
			mock.patch.object(frappe, "db", db), \
			mock.patch.object(frappe, "log_error") as log_error, \
			mock.patch.object(im, "now_datetime", return_value=NOW), \
			mock.patch.object(im, "is_enabled", return_value=enabled), \
			mock.patch.object(im, "get_secret", return_value=key), \
			mock.patch.object(im.requests, "get", get), \
			mock.patch.object(im.integration_log, "start", return_value="IR-9") as start, \
			mock.patch.object(im.integration_log, "complete") as complete, \
			mock.patch.object(im.integration_log, "fail") as fail, \
			mock.patch.object(im, "create_enquiry", return_value="ENQ-1") as ce:
			out = im.run_pull()
		return out, dict(get=get, db=db, start=start, complete=complete, fail=fail, ce=ce, cache=cache, log_error=log_error)

	def test_success_creates_and_advances(self):
		out, m = self.run_pull({"CODE": 200, "STATUS": "SUCCESS", "RESPONSE": [SAMPLE, {**SAMPLE, "UNIQUE_QUERY_ID": "2", "QUERY_TYPE": "B"}]})
		self.assertEqual(out["saved"], 2)
		self.assertEqual(m["ce"].call_count, 2)
		self.assertEqual(m["ce"].call_args_list[1].args[0], "Indiamart-Buy Leads")
		m["db"].set_single_value.assert_called_once_with("Enquiry Integration Settings", "indiamart_last_fetched", NOW)
		m["complete"].assert_called_once()

	def test_key_sent_but_never_logged(self):
		_out, m = self.run_pull({"CODE": 204, "RESPONSE": []})
		self.assertEqual(m["get"].call_args.kwargs["params"]["glusr_crm_key"], "KEY-123")
		logged = repr(m["start"].call_args)
		self.assertNotIn("KEY-123", logged)

	def test_no_leads_204_still_advances(self):
		out, m = self.run_pull({"CODE": 204, "MESSAGE": "There are no leads", "RESPONSE": []})
		self.assertEqual(out["records"], 0)
		m["db"].set_single_value.assert_called_once()

	def test_error_codes_do_not_advance(self):
		for code in (400, 401, 500):
			out, m = self.run_pull({"CODE": code, "MESSAGE": "x", "RESPONSE": []})
			self.assertEqual(out["error"], code)
			m["db"].set_single_value.assert_not_called()
			m["fail"].assert_called_once()
			m["ce"].assert_not_called()

	def test_401_logs_key_problem(self):
		_out, m = self.run_pull({"CODE": 401, "MESSAGE": "expired", "RESPONSE": []})
		m["log_error"].assert_called_once()

	def test_429_backs_off_15_minutes(self):
		cache = FakeCache()
		self.run_pull({"CODE": 429, "MESSAGE": "Too Many Requests", "RESPONSE": []}, cache=cache)
		self.assertTrue(cache.get_value(im.BACKOFF_KEY))
		out, m = self.run_pull({"CODE": 200, "RESPONSE": [SAMPLE]}, cache=cache)
		self.assertIn("skipped", out)
		m["get"].assert_not_called()

	def test_never_calls_within_5_minutes(self):
		cache = FakeCache()
		cache.set_value(im.LAST_CALL_KEY, str(NOW - datetime.timedelta(minutes=3)))
		out, m = self.run_pull({"CODE": 200, "RESPONSE": []}, cache=cache)
		self.assertIn("skipped", out)
		m["get"].assert_not_called()

	def test_switched_off_or_no_key(self):
		self.assertIn("skipped", self.run_pull({}, enabled=False)[0])
		self.assertIn("skipped", self.run_pull({}, key=None)[0])

	def test_network_error_does_not_advance(self):
		out, m = self.run_pull(http_error=ConnectionError("down"))
		self.assertEqual(out["error"], "request failed")
		m["db"].set_single_value.assert_not_called()

	def test_one_bad_lead_does_not_stop_the_rest(self):
		calls = []

		def ce(*a, **k):
			calls.append(a[1])
			if a[1] == "BAD":
				raise RuntimeError("x")
			return "ENQ"

		with mock.patch.object(im, "create_enquiry", side_effect=ce), mock.patch.object(frappe, "db", mock.MagicMock()):
			saved, failed = im.process_records([{**SAMPLE, "UNIQUE_QUERY_ID": "BAD"}, SAMPLE])
		self.assertEqual((saved, failed), (1, 1))
		self.assertEqual(calls, ["BAD", "2797456213"])


class TestHooks(unittest.TestCase):
	def test_cron_registered(self):
		from spl_enquiry import hooks

		self.assertIn("spl_enquiry.integrations.indiamart.pull", hooks.scheduler_events["cron"]["*/10 * * * *"])


if __name__ == "__main__":
	unittest.main()
