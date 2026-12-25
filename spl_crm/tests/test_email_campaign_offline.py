"""Offline tests for SPL Email Campaign rules (no site, no database).

Run: python -m unittest spl_crm.tests.test_email_campaign_offline
"""

import email
import unittest

from spl_crm.email_campaign import rules as R


class StatusTests(unittest.TestCase):
	def test_sales_user_needs_approval(self):
		self.assertEqual(R.can_act("submit", R.DRAFT, approver=False), (True, R.PENDING))
		ok, why = R.can_act("approve", R.PENDING, approver=False)
		self.assertFalse(ok)
		self.assertIn("Sales Manager", why)

	def test_approver_approves_straight_from_draft(self):
		self.assertEqual(R.can_act("approve", R.DRAFT, approver=True), (True, R.SCHEDULED))
		self.assertFalse(R.can_act("submit", R.DRAFT, approver=True)[0])

	def test_no_approval_setting(self):
		self.assertFalse(R.can_act("submit", R.DRAFT, approver=False, require_approval=False)[0])

	def test_moves_need_the_right_status(self):
		self.assertFalse(R.can_act("pause", R.DRAFT, approver=True)[0])
		self.assertFalse(R.can_act("resume", R.RUNNING, approver=True)[0])
		self.assertFalse(R.can_act("cancel", R.COMPLETED, approver=True)[0])
		self.assertEqual(R.can_act("pause", R.RUNNING, approver=False), (True, R.PAUSED))
		self.assertFalse(R.can_act("resume", R.PAUSED, approver=False)[0])
		self.assertFalse(R.can_act("bogus", R.DRAFT, approver=True)[0])

	def test_approver_roles(self):
		self.assertTrue(R.is_approver(["Sales Manager"]))
		self.assertTrue(R.is_approver([], "Administrator"))
		self.assertFalse(R.is_approver(["Sales User"]))


class AddressTests(unittest.TestCase):
	def test_clean_email(self):
		self.assertEqual(R.clean_email("  A.B@Example.COM "), "a.b@example.com")
		for bad in ("", "abc", "a@b", "a b@c.com", "a@b.c", "x@y.com, z@w.com", "<a@b.com>"):
			self.assertIsNone(R.clean_email(bad), bad)

	def test_parse_addresses(self):
		ok, bad = R.parse_addresses("a@x.com, B@x.com\nnot-an-email; a@x.com")
		self.assertEqual(ok, ["a@x.com", "b@x.com"])
		self.assertEqual(bad, ["not-an-email"])


class PlanTests(unittest.TestCase):
	def rows(self):
		return [
			{"party_type": "Customer", "party": "C1", "party_name": "One", "email": "One@x.com"},
			{"party_type": "Lead", "party": "L1", "party_name": "Lead One", "email": "one@x.com"},
			{"party_type": "Lead", "party": "L2", "party_name": "No Mail", "email": ""},
			{"party_type": "Enquiry", "party": "E1", "party_name": "Bad", "email": "bad@"},
			{"party_type": "Lead", "party": "L3", "party_name": "Gone", "email": "gone@x.com"},
			{"party_type": "Lead", "party": "L4", "party_name": "Fine", "email": "fine@x.com"},
		]

	def test_one_row_per_party_with_reasons(self):
		out = R.plan_recipients(self.rows(), unsubscribed={"GONE@x.com"})
		self.assertEqual(len(out), 6)
		self.assertEqual([r["status"] for r in out], [R.R_PENDING, R.R_SKIPPED, R.R_SKIPPED, R.R_SKIPPED, R.R_UNSUBSCRIBED, R.R_PENDING])
		self.assertEqual(out[0]["email"], "one@x.com")
		self.assertIn("Customer C1", out[1]["reason"])
		self.assertEqual(out[2]["reason"], "No email address")
		self.assertEqual(out[3]["reason"], "Not a valid email address")

	def test_send_decision(self):
		self.assertEqual(R.send_decision("a@x.com", set(), False, set())[0], R.R_QUEUED)
		self.assertEqual(R.send_decision("a@x.com", {"a@x.com"}, False, set())[0], R.R_UNSUBSCRIBED)
		self.assertEqual(R.send_decision("a@x.com", set(), True, {"me@x.com"})[0], R.R_SKIPPED)
		self.assertEqual(R.send_decision("ME@x.com", set(), True, {"me@x.com"})[0], R.R_QUEUED)


class PacingTests(unittest.TestCase):
	def test_hours(self):
		self.assertTrue(R.in_hours(9, 9, 21))
		self.assertFalse(R.in_hours(21, 9, 21))
		self.assertFalse(R.in_hours(3, 9, 21))
		self.assertTrue(R.in_hours(3, 0, 0))
		self.assertTrue(R.in_hours(23, 22, 6))
		self.assertTrue(R.in_hours(2, 22, 6))
		self.assertFalse(R.in_hours(12, 22, 6))

	def test_batch_size(self):
		self.assertEqual(R.batch_size(20, 0, 300), 20)
		self.assertEqual(R.batch_size(20, 290, 300), 10)
		self.assertEqual(R.batch_size(20, 300, 300), 0)
		self.assertEqual(R.batch_size(20, 400, 300), 0)
		self.assertEqual(R.batch_size(5000, 0, 100000), R.MAX_SPEED)
		self.assertEqual(R.batch_size(0, 0, 0), R.DEFAULT_SPEED)

	def test_should_pause(self):
		self.assertTrue(R.should_pause(["fail"] * 3, 3))
		self.assertTrue(R.should_pause([None, "fail", None, "fail", "fail", "ok"], 3))
		self.assertFalse(R.should_pause(["fail", "ok", "fail", "fail"], 3))
		self.assertFalse(R.should_pause(["fail", "fail"], 3))

	def test_queue_outcome(self):
		self.assertEqual(R.queue_outcome("Sent", 0, 3), R.R_SENT)
		self.assertIsNone(R.queue_outcome("Error", 1, 3))  # Frappe will retry
		self.assertEqual(R.queue_outcome("Error", 3, 3), R.R_FAILED)
		self.assertEqual(R.queue_outcome("Expired", 0, 3), R.R_FAILED)
		self.assertIsNone(R.queue_outcome("Not Sent", 0, 3))

	def test_totals_and_finished(self):
		t = R.totals({R.R_SENT: 3, R.R_SKIPPED: 1})
		self.assertEqual(t["total"], 4)
		self.assertTrue(R.is_finished(t))
		self.assertFalse(R.is_finished(R.totals({R.R_SENT: 3, R.R_QUEUED: 1})))
		self.assertFalse(R.is_finished(R.totals({})))


class ReadyTests(unittest.TestCase):
	def values(self, **kw):
		v = {"email_account": "Brevo", "sender_name": "Splashjet", "reply_to": "", "subject": "Hi", "message": "<p>Hello</p>"}
		v.update(kw)
		return v

	def test_fingerprint_follows_the_email(self):
		a = R.fingerprint(self.values())
		self.assertEqual(a, R.fingerprint(self.values()))
		self.assertNotEqual(a, R.fingerprint(self.values(subject="Hi!")))
		self.assertNotEqual(a, R.fingerprint(self.values(), ["/files/a.pdf"]))

	def test_ready(self):
		fp = R.fingerprint(self.values())
		self.assertEqual(R.ready_to_send(self.values(), 5, fp, fp), [])
		self.assertIn("Send a test email first.", R.ready_to_send(self.values(), 5, None, fp))
		self.assertTrue(any("changed" in w for w in R.ready_to_send(self.values(), 5, "old", fp)))
		self.assertTrue(any("Nobody" in w for w in R.ready_to_send(self.values(), 0, fp, fp)))
		self.assertTrue(any("Write the email" in w for w in R.ready_to_send(self.values(message="<p><br></p>"), 5, fp, fp)))
		# test rule switched off: untested or changed email is fine, other checks still apply
		self.assertEqual(R.ready_to_send(self.values(), 5, None, fp, require_test=False), [])
		self.assertEqual(R.ready_to_send(self.values(), 5, "old", fp, require_test=False), [])
		self.assertTrue(any("Nobody" in w for w in R.ready_to_send(self.values(), 0, None, fp, require_test=False)))


class WhenTests(unittest.TestCase):
	def test_hint(self):
		self.assertEqual(R.test_hint(None, "a"), "never")
		self.assertEqual(R.test_hint("a", "a"), None)
		self.assertEqual(R.test_hint("old", "a"), "changed")

	def test_when_to_send(self):
		from datetime import datetime, timedelta
		now = datetime(2026, 12, 24, 12, 0)
		self.assertEqual(R.when_to_send("now", None, now), ("Now", None))
		later = now + timedelta(hours=2)
		self.assertEqual(R.when_to_send("later", later, now), ("Later", later))
		for bad in [("later", None), ("later", now - timedelta(minutes=1)), ("later", now), ("soon", later)]:
			with self.assertRaises(ValueError):
				R.when_to_send(bad[0], bad[1], now)


class TimerTests(unittest.TestCase):
	def test_timer_sleep(self):
		self.assertEqual(R.timer_sleep(52, 5), 5)
		self.assertEqual(R.timer_sleep(2.5, 5), 2.5)
		self.assertEqual(R.timer_sleep(0, 5), 0.2)
		self.assertEqual(R.timer_sleep(-3, 5), 0.2)


class SendNowTests(unittest.TestCase):
	def test_send_now_takes_whatever_is_left_today(self):
		self.assertEqual(R.send_now_size(0, 300), 300)
		self.assertEqual(R.send_now_size(250, 300), 50)
		self.assertEqual(R.send_now_size(300, 300), 0)
		self.assertEqual(R.send_now_size(400, 300), 0)
		self.assertEqual(R.send_now_size(0, None), R.DEFAULT_DAILY_LIMIT)


class HeaderTests(unittest.TestCase):
	RAW = "Content-Type: multipart/mixed; boundary=\"b\"\nMIME-Version: 1.0\nSubject: Hi\nFrom: a@x.com\nTo: b@y.com\n\n--b\nContent-Type: text/plain\n\nbody\n--b--\n"

	def test_adds_one_click_headers(self):
		url = "https://erp.example.com/api/method/x?email=b%40y.com&doctype=SPL+Email+Campaign&name=EMC-00001&_signature=abc"
		out = R.add_list_unsubscribe(self.RAW, url)
		msg = email.message_from_string(out)
		self.assertEqual(msg["List-Unsubscribe"], f"<{url}>")
		self.assertEqual(msg["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
		self.assertEqual(msg["Subject"], "Hi")
		self.assertTrue(out.endswith("--b--\n"))
		self.assertEqual(R.add_list_unsubscribe(out, url), out)  # not twice

	def test_crlf_and_edge_cases(self):
		raw = self.RAW.replace("\n", "\r\n")
		out = R.add_list_unsubscribe(raw, "https://u")
		self.assertIn("\r\nList-Unsubscribe: <https://u>\r\nList-Unsubscribe-Post: List-Unsubscribe=One-Click\r\n\r\n", out)
		self.assertEqual(R.add_list_unsubscribe("no header block", "https://u"), "no header block")
		self.assertEqual(R.add_list_unsubscribe(self.RAW, ""), self.RAW)


if __name__ == "__main__":
	unittest.main()
