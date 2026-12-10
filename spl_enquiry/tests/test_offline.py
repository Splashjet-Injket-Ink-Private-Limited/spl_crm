"""Offline checks that need no site and no database. Run with:

    cd /home/frappe/frappe-bench/apps/spl_enquiry && ../../env/bin/python -m unittest spl_enquiry.tests.test_offline -v
"""

import ast
import json
import os
import unittest

from spl_enquiry.utils.redact import MASK, redact

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_JSON = os.path.join(
	APP_DIR, "spl_enquiry", "doctype", "enquiry_integration_settings", "enquiry_integration_settings.json"
)
SETTINGS_PY = SETTINGS_JSON[:-5] + ".py"

SWITCHES = ("enable_website", "enable_indiamart", "enable_meta", "enable_google_ads")
SECRETS = (
	"website_secret",
	"indiamart_crm_key",
	"meta_app_secret",
	"meta_verify_token",
	"meta_page_token",
	"google_ads_key",
)


class TestSettingsDocType(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		with open(SETTINGS_JSON) as f:
			cls.doc = json.load(f)
		cls.fields = {f["fieldname"]: f for f in cls.doc["fields"]}

	def test_is_single_in_own_module(self):
		self.assertEqual(self.doc["name"], "Enquiry Integration Settings")
		self.assertEqual(self.doc["module"], "SPL Enquiry")
		self.assertEqual(self.doc["issingle"], 1)

	def test_field_order_matches_fields(self):
		self.assertEqual(self.doc["field_order"], [f["fieldname"] for f in self.doc["fields"]])
		self.assertEqual(len(self.fields), len(self.doc["fields"]), "duplicate fieldname")

	def test_every_source_is_off_by_default(self):
		for name in SWITCHES + ("test_mode",):
			self.assertEqual(self.fields[name]["fieldtype"], "Check", name)
			self.assertEqual(self.fields[name].get("default"), "0", name)

	def test_no_whatsapp_switch(self):
		self.assertFalse([f for f in self.fields if "whatsapp" in f])

	def test_secrets_are_password_fields(self):
		for name in SECRETS:
			self.assertEqual(self.fields[name]["fieldtype"], "Password", name)

	def test_other_fields(self):
		self.assertEqual(self.fields["indiamart_last_fetched"]["fieldtype"], "Datetime")
		self.assertEqual(self.fields["meta_graph_version"]["fieldtype"], "Data")
		self.assertEqual(self.fields["repeat_window_days"]["fieldtype"], "Int")
		self.assertEqual(self.fields["repeat_window_days"]["default"], "30")

	def test_only_system_manager(self):
		self.assertEqual([p["role"] for p in self.doc["permissions"]], ["System Manager"])

	def test_controller_class_name_and_requirements(self):
		with open(SETTINGS_PY) as f:
			tree = ast.parse(f.read())
		classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
		self.assertEqual(classes, ["EnquiryIntegrationSettings"])
		# every secret named in SOURCE_REQUIREMENTS exists as a field
		source = open(SETTINGS_PY).read()
		for name in SECRETS:
			self.assertIn(f'"{name}"', source)


class TestRedact(unittest.TestCase):
	def test_masks_secret_keys_at_any_depth(self):
		data = {
			"google_key": "abc",
			"lead": {"name": "A", "Authorization": "token x:y", "items": [{"api_secret": "s", "phone": "9"}]},
			"X-Hub-Signature-256": "sha256=...",
			"verify_token": "t",
		}
		out = redact(data)
		self.assertEqual(out["google_key"], MASK)
		self.assertEqual(out["lead"]["Authorization"], MASK)
		self.assertEqual(out["lead"]["items"][0]["api_secret"], MASK)
		self.assertEqual(out["lead"]["items"][0]["phone"], "9")
		self.assertEqual(out["X-Hub-Signature-256"], MASK)
		self.assertEqual(out["verify_token"], MASK)
		self.assertEqual(out["lead"]["name"], "A")

	def test_does_not_change_input(self):
		data = {"secret": "x"}
		redact(data)
		self.assertEqual(data["secret"], "x")

	def test_keeps_empty_values_and_scalars(self):
		self.assertEqual(redact({"token": ""}), {"token": ""})
		self.assertEqual(redact("plain"), "plain")
		self.assertEqual(redact(5), 5)


if __name__ == "__main__":
	unittest.main()
