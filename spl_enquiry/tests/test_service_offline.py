"""Offline tests for enquiry_service and matching: no site, no database (Frappe calls are mocked).

    cd /home/frappe/frappe-bench/apps/spl_enquiry
    PYTHONPATH=../splinh ../../env/bin/python -m unittest discover -s spl_enquiry/tests -t . -v
"""

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from splinh.custom.phone_normalize import normalize_phone_key

from spl_enquiry import enquiry_service as svc
from spl_enquiry import matching

SOURCES = "Website\nIndiamart-Enquiry\nIndiamart-Buy Leads\nFacebook Form\nInstagram Form\nGoogle Ads Lead Form"
SUB_SOURCES = "\nDirect Enquiry\nBuyLead\nCall\nLead Form"
FIELDS = (
	"naming_series enquiry_date source sub_source source_reference_id full_name business_name phone whatsapp_no "
	"alt_phone email alt_email city status match_status matched_by matched_contact matched_customer lead "
	"enquiry_datetime synced_on sync_error raw_payload utm_source"
).split()


class FakeMeta:
	fields = [SimpleNamespace(fieldname=f) for f in FIELDS]

	def get_field(self, name):
		return {
			"source": SimpleNamespace(options=SOURCES),
			"sub_source": SimpleNamespace(options=SUB_SOURCES),
		}.get(name)


class FakeDoc(dict):
	"""Enough of a Document for the service: attribute access, update, insert."""

	inserted = []

	def __getattr__(self, k):
		return self.get(k)

	def __setattr__(self, k, v):
		self[k] = v

	def insert(self, ignore_permissions=False):
		self["name"] = f"ENQ-TEST-{len(FakeDoc.inserted) + 1}"
		FakeDoc.inserted.append(self)
		return self


class TestPureHelpers(unittest.TestCase):
	def test_phone_normalisation_uses_splinh_rules(self):
		out = svc.normalise_contact_fields(
			{"phone": " 9225144953 ", "whatsapp_no": "+91-92251 44953", "alt_phone": "12", "email": " A@B.COM "},
			normalize_phone_key,
		)
		self.assertEqual(out["phone"], "+919225144953")
		self.assertEqual(out["whatsapp_no"], "+919225144953")
		self.assertEqual(out["alt_phone"], "12")  # not a usable number: kept as typed
		self.assertEqual(out["email"], "a@b.com")

	def test_phone_variants_cover_old_spellings(self):
		v = matching.phone_variants("09225144953", "+919225144953")
		for s in ("09225144953", "+919225144953", "9225144953", "919225144953"):
			self.assertIn(s, v)

	def test_filter_fields_drops_protected_and_unknown(self):
		out = svc.filter_fields(
			{"full_name": "A", "match_status": "Existing Customer", "lead": "X", "nope": 1, "city": ""}, set(FIELDS)
		)
		self.assertEqual(out, {"full_name": "A"})

	def test_payload_text_masks_secrets(self):
		text = svc.payload_text(json.dumps({"google_key": "s3cret", "lead_id": "L1"}))
		self.assertNotIn("s3cret", text)
		self.assertIn("L1", text)

	def test_lock_name_fits_mariadb(self):
		self.assertLessEqual(len(svc.lock_name("Indiamart-Buy Leads", "x" * 500)), 64)

	def test_public_shape_is_the_banner_shape(self):
		r = {"customers": [], "leads": [], "contacts": [], "matched_by": [], "previous_enquiries": 0, "last_enquiry": None, "_recent_previous": 0}
		self.assertEqual(
			sorted(matching.public_shape(r)),
			sorted(["customers", "leads", "contacts", "matched_by", "previous_enquiries", "last_enquiry"]),
		)


class TestMatchStatus(unittest.TestCase):
	BASE = {"customers": [], "leads": [], "contacts": [], "matched_by": [], "_recent_previous": 0}

	def status(self, **kw):
		return matching.tag_values({**self.BASE, **kw})

	def test_existing_customer_wins(self):
		t = self.status(customers=[{"name": "C1"}], leads=[{"name": "L1"}], contacts=[{"name": "P1"}], matched_by=["Phone"], _recent_previous=2)
		self.assertEqual(t["match_status"], "Existing Customer")
		self.assertEqual((t["matched_customer"], t["lead"], t["matched_contact"]), ("C1", "L1", "P1"))
		self.assertEqual(t["matched_by"], "Phone")

	def test_existing_lead(self):
		t = self.status(leads=[{"name": "L1"}], contacts=[{"name": "P1"}], matched_by=["Email"])
		self.assertEqual(t["match_status"], "Existing Lead")
		self.assertEqual(t["matched_by"], "Email")

	def test_existing_contact(self):
		self.assertEqual(self.status(contacts=[{"name": "P1"}], matched_by=["Phone"])["match_status"], "Existing Contact")

	def test_repeat_enquiry(self):
		t = self.status(_recent_previous=1)
		self.assertEqual(t["match_status"], "Repeat Enquiry")
		self.assertIsNone(t["matched_customer"])

	def test_new(self):
		t = self.status()
		self.assertEqual(t["match_status"], "New")
		self.assertIsNone(t["matched_by"])


class TestCreateEnquiry(unittest.TestCase):
	def setUp(self):
		FakeDoc.inserted = []
		self.store = {}  # (source, ref) -> name, stands in for the Enquiry table
		self.patches = [
			mock.patch.object(frappe, "db", mock.MagicMock()),
			mock.patch.object(frappe, "get_meta", return_value=FakeMeta()),
			mock.patch.object(frappe, "new_doc", side_effect=lambda dt: FakeDoc(doctype=dt)),
			mock.patch.object(frappe, "get_traceback", return_value="traceback"),
			mock.patch.object(frappe, "log_error"),
			mock.patch.object(svc, "now_datetime", return_value=datetime.datetime(2026, 12, 10, 15, 0, 0)),
			mock.patch.object(svc, "_existing", side_effect=lambda s, r: self.store.get((s, r))),
			mock.patch.object(svc, "repeat_window_days", return_value=30),
			mock.patch.object(svc.matching, "_conf", return_value=("91", 10)),
			mock.patch.object(svc.integration_log, "start", return_value="IR-1"),
			mock.patch.object(svc.integration_log, "complete"),
			mock.patch.object(svc.integration_log, "fail"),
		]
		for p in self.patches:
			p.start()
		frappe.db.sql.return_value = [[1]]  # GET_LOCK succeeds
		self.find = mock.patch.object(
			svc.matching,
			"find_existing",
			return_value={"customers": [{"name": "C1"}], "leads": [], "contacts": [{"name": "P1"}], "matched_by": ["Phone"], "_recent_previous": 0},
		)
		self.find.start()

	def tearDown(self):
		self.find.stop()
		for p in reversed(self.patches):
			p.stop()

	def create(self, ref="Q1", **data):
		name = svc.create_enquiry(
			"Indiamart-Enquiry", ref, {"full_name": "A", "phone": "9225144953", **data}, {"UNIQUE_QUERY_ID": ref}, sub_source="Direct Enquiry"
		)
		if FakeDoc.inserted and FakeDoc.inserted[-1].name == name:
			self.store[("Indiamart-Enquiry", ref)] = name
		return name

	def test_creates_and_tags(self):
		name = self.create()
		doc = FakeDoc.inserted[0]
		self.assertEqual(name, doc.name)
		self.assertEqual(doc.source, "Indiamart-Enquiry")
		self.assertEqual(doc.sub_source, "Direct Enquiry")
		self.assertEqual(doc.source_reference_id, "Q1")
		self.assertEqual(doc.phone, "+919225144953")
		self.assertEqual(doc.match_status, "Existing Customer")
		self.assertEqual(doc.matched_customer, "C1")
		self.assertIsNotNone(doc.synced_on)
		self.assertIsNotNone(doc.enquiry_datetime)
		self.assertIn("UNIQUE_QUERY_ID", doc.raw_payload)
		svc.integration_log.complete.assert_called()

	def test_idempotent_on_source_and_ref(self):
		first = self.create("Q7")
		second = self.create("Q7")
		self.assertEqual(first, second)
		self.assertEqual(len(FakeDoc.inserted), 1)
		self.assertTrue(svc.integration_log.complete.call_args.kwargs["output"]["duplicate"])

	def test_different_ref_creates_new(self):
		self.create("Q1")
		self.create("Q2")
		self.assertEqual(len(FakeDoc.inserted), 2)

	def test_lock_is_taken_and_released(self):
		self.create("Q9")
		sqls = [c.args[0] for c in frappe.db.sql.call_args_list]
		self.assertTrue(any("GET_LOCK" in s for s in sqls))
		self.assertTrue(any("RELEASE_LOCK" in s for s in sqls))

	def test_matching_error_never_blocks_save(self):
		self.find.stop()
		with mock.patch.object(svc.matching, "find_existing", side_effect=RuntimeError("boom")):
			name = self.create("Q3")
		self.find.start()
		doc = FakeDoc.inserted[0]
		self.assertEqual(doc.name, name)
		self.assertIsNone(doc.match_status)
		self.assertIn("Matching failed", doc.sync_error)

	def test_channel_cannot_set_protected_fields(self):
		self.create("Q4", match_status="New", lead="EVIL", status="Converted To New Lead and New Opportunity")
		doc = FakeDoc.inserted[0]
		self.assertEqual(doc.match_status, "Existing Customer")
		self.assertIsNone(doc.lead)
		self.assertIsNone(doc.get("status"))

	def test_unknown_source_fails_and_is_logged(self):
		with self.assertRaises(svc.EnquiryError):
			svc.create_enquiry("Carrier Pigeon", "X", {}, {"x": 1})
		svc.integration_log.fail.assert_called()
		frappe.db.rollback.assert_called()

	def test_insert_failure_marks_log_failed_and_reraises(self):
		with mock.patch.object(FakeDoc, "insert", side_effect=frappe.ValidationError("bad")):
			with self.assertRaises(frappe.ValidationError):
				self.create("Q5")
		svc.integration_log.fail.assert_called_once()
		frappe.db.rollback.assert_called()
		frappe.db.commit.assert_called()

	def test_unknown_sub_source_is_dropped_not_fatal(self):
		svc.create_enquiry("Website", "W1", {"full_name": "A"}, {}, sub_source="Not An Option")
		self.assertIsNone(FakeDoc.inserted[0].sub_source)


if __name__ == "__main__":
	unittest.main()
