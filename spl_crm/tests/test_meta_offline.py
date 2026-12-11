"""Offline tests for Meta Lead Ads: handshake, signature, notification parsing, lead mapping, Graph
error handling and the webhook/job flow with Frappe mocked. No site, no database, no network."""

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from spl_crm.api import meta as api
from spl_crm.integrations import meta as m

SECRET = "app-secret"
VERIFY = "my-verify-token"


def notification(*ids, field="leadgen"):
	changes = [
		{"field": field, "value": {"leadgen_id": i, "page_id": 111, "form_id": 222, "ad_id": 333, "adgroup_id": 444, "created_time": 1765360800}}
		for i in ids
	]
	return {"object": "page", "entry": [{"id": 111, "time": 1765360800, "changes": changes}]}


LEAD = {
	"id": "9001",
	"created_time": "2026-12-10T10:30:00+0000",
	"ad_id": "333",
	"ad_name": "Ink refill - Diwali",
	"adset_id": "555",
	"adset_name": "Delhi 25-45",
	"campaign_id": "777",
	"campaign_name": "Winter Ink Sale",
	"form_id": "222",
	"platform": "ig",
	"is_organic": False,
	"field_data": [
		{"name": "full_name", "values": ["Ravi Kumar"]},
		{"name": "email", "values": ["Ravi@Example.com"]},
		{"name": "phone_number", "values": ["+919876543210"]},
		{"name": "city", "values": ["Delhi"]},
		{"name": "which_printer_do_you_use?", "values": ["Epson L3150"]},
		{"name": "monthly_quantity", "values": ["10", "20"]},
		{"name": "empty_one", "values": []},
	],
}


class TestHandshake(unittest.TestCase):
	def args(self, **kw):
		base = {"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "1158201444"}
		base.update(kw)
		return base

	def test_valid(self):
		self.assertEqual(api.verify_subscription(self.args(), VERIFY), "1158201444")

	def test_wrong_token_mode_or_unset(self):
		self.assertIsNone(api.verify_subscription(self.args(**{"hub.verify_token": "x"}), VERIFY))
		self.assertIsNone(api.verify_subscription(self.args(**{"hub.mode": "unsubscribe"}), VERIFY))
		self.assertIsNone(api.verify_subscription(self.args(), None))

	def test_challenge_must_be_plain(self):
		self.assertIsNone(api.verify_subscription(self.args(**{"hub.challenge": "<script>"}), VERIFY))
		self.assertIsNone(api.verify_subscription(self.args(**{"hub.challenge": ""}), VERIFY))


class TestSignature(unittest.TestCase):
	def test_valid_and_tampered(self):
		raw = json.dumps(notification("1")).encode()
		sig = api.sign(raw, SECRET)
		self.assertTrue(sig.startswith("sha256="))
		self.assertTrue(api.verify_signature(raw, sig, SECRET))
		self.assertFalse(api.verify_signature(raw + b" ", sig, SECRET))
		self.assertFalse(api.verify_signature(raw, api.sign(raw, "other"), SECRET))
		self.assertFalse(api.verify_signature(raw, None, SECRET))
		self.assertFalse(api.verify_signature(raw, sig, None))

	def test_bare_hex_refused(self):
		raw = b"{}"
		self.assertFalse(api.verify_signature(raw, api.sign(raw, SECRET).split("=", 1)[1], SECRET))


class TestNotification(unittest.TestCase):
	def test_leadgen_only(self):
		body = notification("1", "2")
		body["entry"][0]["changes"].append({"field": "feed", "value": {"x": 1}})
		got = m.leadgen_changes(body)
		self.assertEqual([v["leadgen_id"] for v in got], ["1", "2"])
		self.assertEqual(got[0]["form_id"], "222")  # ids become strings

	def test_other_objects_and_junk(self):
		self.assertEqual(m.leadgen_changes({"object": "instagram", "entry": []}), [])
		self.assertEqual(m.leadgen_changes([]), [])
		self.assertEqual(m.leadgen_changes({"object": "page", "entry": [{"changes": [{"field": "leadgen", "value": {}}]}]}), [])


class TestMapping(unittest.TestCase):
	def test_instagram_lead_with_campaign(self):
		source, sub, ref, data = m.map_lead(LEAD, tz_name="Asia/Kolkata")
		self.assertEqual((source, sub, ref), ("Instagram Form", "Lead Form", "9001"))
		self.assertEqual(data["full_name"], "Ravi Kumar")
		self.assertEqual(data["email"], "Ravi@Example.com")  # lower-cased later by create_enquiry
		self.assertEqual(data["phone"], "+919876543210")
		self.assertEqual(data["city"], "Delhi")
		self.assertEqual(data["ad_id"], "333")
		self.assertEqual(data["ad_name"], "Ink refill - Diwali")
		self.assertEqual(data["form_id"], "222")
		self.assertEqual(data["utm_campaign"], "Winter Ink Sale")
		self.assertEqual(data["utm_content"], "Delhi 25-45")
		self.assertEqual(data["utm_source"], "instagram")
		self.assertEqual(data["enquiry_datetime"], datetime.datetime(2026, 12, 10, 16, 0, 0))
		msg = data["enquiry_message"]
		self.assertIn("Campaign: Winter Ink Sale", msg)
		self.assertIn("Ad: Ink refill - Diwali", msg)
		self.assertIn("Which printer do you use: Epson L3150", msg)
		self.assertIn("Monthly quantity: 10, 20", msg)
		self.assertNotIn("Empty one", msg)
		self.assertEqual(data["data_consent_to_response"], 1)
		self.assertNotIn("data_consent_to_market", data)

	def test_facebook_and_unknown_platform(self):
		self.assertEqual(m.source_for("fb"), "Facebook Form")
		self.assertEqual(m.source_for(None), "Facebook Form")
		self.assertEqual(m.source_for("IG"), "Instagram Form")

	def test_base_fields_only_uses_notification(self):
		lead = {"id": "9002", "created_time": "2026-12-10T00:00:00+0000", "field_data": [{"name": "first_name", "values": ["Asha"]}, {"name": "last_name", "values": ["Rao"]}]}
		source, _sub, _ref, data = m.map_lead(lead, {"ad_id": "333", "form_id": "222"}, "Asia/Kolkata")
		self.assertEqual(source, "Facebook Form")
		self.assertEqual(data["full_name"], "Asha Rao")
		self.assertEqual((data["ad_id"], data["form_id"]), ("333", "222"))
		self.assertNotIn("utm_campaign", data)
		self.assertNotIn("enquiry_message", data)

	def test_organic_flag_and_no_id(self):
		_s, _sub, _r, data = m.map_lead({"id": "1", "is_organic": True}, tz_name="UTC")
		self.assertIn("Organic lead", data["enquiry_message"])
		with self.assertRaises(ValueError):
			m.map_lead({}, tz_name="UTC")

	def test_times(self):
		self.assertEqual(m.parse_created_time(1765360800, "UTC"), datetime.datetime(2025, 12, 10, 10, 0))
		self.assertEqual(m.parse_created_time("1765360800", "Asia/Kolkata"), datetime.datetime(2025, 12, 10, 15, 30))
		self.assertIsNone(m.parse_created_time("yesterday", "UTC"))
		self.assertIsNone(m.parse_created_time(None, "UTC"))


class FakeResp:
	def __init__(self, status, body):
		self.status_code, self._body = status, body

	def json(self):
		return self._body


class TestGraph(unittest.TestCase):
	def test_token_sent_as_param_and_never_in_error(self):
		with mock.patch.object(m.requests, "get", side_effect=ConnectionError("https://graph.facebook.com/x?access_token=SECRET")):
			with self.assertRaises(m.GraphError) as cm:
				m.get_lead("1", "SECRET", "v27.0")
		self.assertNotIn("SECRET", json.dumps(cm.exception.public()))

	def test_retries_with_base_fields_on_field_error(self):
		calls = []

		def fake(url, params, timeout):
			calls.append(params["fields"])
			if len(calls) == 1:
				return FakeResp(400, {"error": {"message": "(#100) Tried accessing nonexisting field (campaign_name)", "code": 100}})
			return FakeResp(200, {"id": "1"})

		with mock.patch.object(m.requests, "get", side_effect=fake):
			self.assertEqual(m.get_lead("1", "T", "v27.0"), {"id": "1"})
		self.assertEqual(calls, [m.LEAD_FIELDS, m.BASE_LEAD_FIELDS])

	def test_token_error(self):
		with mock.patch.object(m.requests, "get", return_value=FakeResp(400, {"error": {"message": "Session has expired", "code": 190}})):
			with self.assertRaises(m.GraphError) as cm:
				m.get_lead("1", "T", "v27.0")
		self.assertEqual(cm.exception.code, 190)


class TestFetchJob(unittest.TestCase):
	def run_job(self, enabled=True, existing=None, lead=LEAD, graph_exc=None):
		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(m, "is_enabled", return_value=enabled), \
			mock.patch.object(m, "already_saved", return_value=existing), \
			mock.patch.object(m, "graph_version", return_value="v27.0"), \
			mock.patch.object(m, "get_secret", return_value="T"), \
			mock.patch.object(m, "get_system_timezone", return_value="Asia/Kolkata"), \
			mock.patch.object(m, "get_lead", side_effect=graph_exc, return_value=lead) as gl, \
			mock.patch.object(m.integration_log, "start", return_value="IR-9"), \
			mock.patch.object(m.integration_log, "fail") as fail, \
			mock.patch.object(m, "create_enquiry", return_value="ENQ-1") as ce, \
			mock.patch.object(frappe, "log_error") as le:
			frappe.db.exists.return_value = False
			out = m.fetch_lead("9001", {"leadgen_id": "9001"})
		return out, gl, ce, fail, le

	def test_saves(self):
		out, _gl, ce, _f, _le = self.run_job()
		self.assertEqual(out, {"enquiry": "ENQ-1"})
		args = ce.call_args
		self.assertEqual(args.args[:2], ("Instagram Form", "9001"))
		self.assertEqual(args.kwargs, {"sub_source": "Lead Form", "log_name": "IR-9"})
		self.assertNotIn("campaign", args.args[2])  # no Campaign record of that name

	def test_switched_off_or_duplicate_makes_no_call(self):
		out, gl, ce, _f, _le = self.run_job(enabled=False)
		self.assertIn("skipped", out)
		out, gl, ce, _f, _le = self.run_job(existing="ENQ-0")
		self.assertEqual(out, {"duplicate": "ENQ-0"})
		gl.assert_not_called()
		ce.assert_not_called()

	def test_token_error_logged(self):
		out, _gl, ce, fail, le = self.run_job(graph_exc=m.GraphError("expired", code=190, http_status=400))
		self.assertEqual(out["code"], 190)
		fail.assert_called_once()
		le.assert_called_once()
		ce.assert_not_called()


class TestWebhook(unittest.TestCase):
	def call(self, method="POST", raw=None, sig=None, enabled=True, args=None, enqueue_exc=None):
		raw = raw if raw is not None else json.dumps(notification("9001", "9002")).encode()
		headers = {"X-Hub-Signature-256": sig if sig is not None else api.sign(raw, SECRET)}
		request = SimpleNamespace(method=method, args=args or {}, content_length=len(raw), get_data=lambda: raw, headers=headers)
		secrets = {"meta_app_secret": SECRET, "meta_verify_token": VERIFY}
		with mock.patch.object(frappe, "local", SimpleNamespace(request=request)), \
			mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(api, "is_enabled", return_value=enabled), \
			mock.patch.object(api, "get_secret", side_effect=secrets.get), \
			mock.patch.object(api.integration_log, "start", return_value="IR-1") as start, \
			mock.patch.object(api.integration_log, "complete"), \
			mock.patch.object(api.integration_log, "fail") as fail, \
			mock.patch.object(api.meta_leads, "enqueue_fetch", side_effect=enqueue_exc) as eq:
			resp = api.webhook()
		return resp.status_code, resp.get_data(as_text=True), eq, start, fail

	def test_post_queues_each_lead(self):
		status, text, eq, start, _f = self.call()
		self.assertEqual((status, text), (200, "EVENT_RECEIVED"))
		self.assertEqual([c.args[0]["leadgen_id"] for c in eq.call_args_list], ["9001", "9002"])
		start.assert_called_once()

	def test_bad_signature_not_stored(self):
		status, _t, eq, start, _f = self.call(sig="sha256=00")
		self.assertEqual(status, 403)
		start.assert_not_called()
		eq.assert_not_called()

	def test_switched_off(self):
		self.assertEqual(self.call(enabled=False)[0], 404)
		self.assertEqual(self.call(method="GET", enabled=False)[0], 404)

	def test_get_handshake(self):
		ok = {"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "42"}
		self.assertEqual(self.call(method="GET", args=ok)[:2], (200, "42"))
		bad = dict(ok, **{"hub.verify_token": "nope"})
		self.assertEqual(self.call(method="GET", args=bad)[0], 403)

	def test_bad_json(self):
		self.assertEqual(self.call(raw=b"not json")[0], 400)

	def test_queue_failure_returns_500_so_meta_retries(self):
		status, _t, _eq, _s, fail = self.call(enqueue_exc=RuntimeError("redis down"))
		self.assertEqual(status, 500)
		fail.assert_called_once()

	def test_non_lead_notification_is_acknowledged(self):
		raw = json.dumps(notification("1", field="feed")).encode()
		status, _t, eq, _s, _f = self.call(raw=raw)
		self.assertEqual(status, 200)
		eq.assert_not_called()


class TestImport(unittest.TestCase):
	def test_test_lead_detection(self):
		self.assertTrue(m.is_test_lead({"field_data": [{"name": "full_name", "values": ["<test lead: dummy data for full_name>"]}]}))
		self.assertFalse(m.is_test_lead(LEAD))
		self.assertFalse(m.is_test_lead({}))

	def test_since_timestamp_is_local_midnight(self):
		self.assertEqual(m.since_timestamp("2026-09-01", "Asia/Kolkata"), int(datetime.datetime(2026, 8, 31, 18, 30, tzinfo=datetime.UTC).timestamp()))

	def run_import(self, pages, already=(), save_fails=()):
		def fake_get(url, params, token):
			key = "forms" if url.endswith("/leadgen_forms") else url.split("/v27.0/")[1]
			return pages[key].pop(0)

		saved = []

		def fake_save(lead, n, log_name=None):
			if lead["id"] in save_fails:
				return {"error": "x"}
			saved.append((lead, n))
			return {"enquiry": "E-" + lead["id"]}

		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(m, "is_enabled", return_value=True), \
			mock.patch.object(m, "get_secret", return_value="T"), \
			mock.patch.object(m, "graph_version", return_value="v27.0"), \
			mock.patch.object(m, "get_system_timezone", return_value="Asia/Kolkata"), \
			mock.patch.object(m, "_get", side_effect=fake_get), \
			mock.patch.object(m, "already_saved", side_effect=lambda i: "ENQ-0" if i in already else None), \
			mock.patch.object(m, "_save", side_effect=fake_save), \
			mock.patch.object(m.integration_log, "start", return_value="IR-I"), \
			mock.patch.object(m.integration_log, "complete") as complete, \
			mock.patch.object(m.integration_log, "fail") as fail, \
			mock.patch.object(frappe, "publish_realtime"), \
			mock.patch.object(frappe, "log_error"):
			out = m.run_import("2026-09-01", "464833870303758", notify_user="a@b.c")
		return out, saved, complete, fail

	def test_imports_all_forms_with_paging_and_skips(self):
		test_lead = {"id": "T1", "created_time": "2026-12-11T05:32:41+0000", "field_data": [{"name": "email", "values": ["<test lead: dummy data for email>"]}]}
		pages = {
			"forms": [{"data": [{"id": "F1", "name": "Canon PRO"}, {"id": "F2", "name": "Dealer"}]}],
			"F1/leads": [
				{"data": [{"id": "L1", "created_time": "2026-10-02T10:00:00+0000"}, {"id": "L2", "created_time": "2026-09-05T10:00:00+0000"}],
				 "paging": {"cursors": {"after": "C1"}, "next": "https://graph/...access_token=T"}},
				{"data": [test_lead]},
			],
			"F2/leads": [{"data": [{"id": "L3", "created_time": "2026-11-01T10:00:00+0000"}, {"id": "L4", "created_time": "2026-11-02T10:00:00+0000"}]}],
		}
		out, saved, complete, fail = self.run_import(pages, already={"L2"}, save_fails={"L4"})
		self.assertEqual((out["forms"], out["leads"], out["saved"], out["already_saved"], out["test_leads_skipped"], out["failed"]), (2, 5, 2, 1, 1, 1))
		self.assertEqual(out["oldest_lead"], "2026-09-05T10:00:00+0000")
		self.assertEqual(out["per_form"], {"Canon PRO": 3, "Dealer": 2})
		self.assertEqual([lead["id"] for lead, _n in saved], ["L1", "L3"])
		self.assertEqual(saved[0][0]["form_id"], "F1")
		self.assertTrue(saved[0][1]["imported"])
		complete.assert_called_once()
		fail.assert_not_called()

	def test_field_error_falls_back_to_basic_fields(self):
		calls = []

		def fake_get(url, params, token):
			if url.endswith("/leadgen_forms"):
				return {"data": [{"id": "F1", "name": "x"}]}
			calls.append(params["fields"])
			if params["fields"] == m.LEAD_FIELDS:
				raise m.GraphError("(#100) Tried accessing nonexisting field (campaign_name)", code=100)
			return {"data": [{"id": "L1"}]}

		with mock.patch.object(m, "_get", side_effect=fake_get):
			leads = list(m._form_leads("F1", "[]", "T", "v27.0"))
		self.assertEqual(leads, [{"id": "L1"}])
		self.assertEqual(calls, [m.LEAD_FIELDS, m.BASE_LEAD_FIELDS])

	def test_graph_error_stops_and_reports(self):
		def boom(url, params, token):
			raise m.GraphError("expired", code=190)

		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch.object(m, "is_enabled", return_value=True), \
			mock.patch.object(m, "get_secret", return_value="T"), \
			mock.patch.object(m, "graph_version", return_value="v27.0"), \
			mock.patch.object(m, "get_system_timezone", return_value="Asia/Kolkata"), \
			mock.patch.object(m, "_get", side_effect=boom), \
			mock.patch.object(m.integration_log, "start", return_value="IR-I"), \
			mock.patch.object(m.integration_log, "fail") as fail, \
			mock.patch.object(frappe, "publish_realtime"), \
			mock.patch.object(frappe, "log_error") as le:
			out = m.run_import("2026-09-01", "1")
		self.assertEqual(out["code"], 190)
		fail.assert_called_once()
		le.assert_called_once()

	def test_switched_off(self):
		with mock.patch.object(m, "is_enabled", return_value=False):
			self.assertIn("skipped", m.run_import("2026-09-01", "1"))


if __name__ == "__main__":
	unittest.main()
