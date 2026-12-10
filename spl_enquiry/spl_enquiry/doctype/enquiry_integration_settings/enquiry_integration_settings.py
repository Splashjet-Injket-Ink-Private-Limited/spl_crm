# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

# (enable checkbox, label, Password fields that must be set before it can be switched on)
SOURCE_REQUIREMENTS = (
	("enable_website", "Website Form", ("website_secret",)),
	("enable_indiamart", "IndiaMART", ("indiamart_push_token",)),
	("enable_meta", "Meta Lead Ads", ("meta_app_secret", "meta_verify_token", "meta_page_token")),
	("enable_google_ads", "Google Ads Lead Form", ("google_ads_key",)),
)

PASSWORD_FIELDS = tuple(sorted({f for _check, _label, fields in SOURCE_REQUIREMENTS for f in fields}))


class EnquiryIntegrationSettings(Document):
	"""On/off switches and encrypted keys for every enquiry source.

	Read through spl_enquiry.utils.settings, never directly. System Manager only.
	"""

	def validate(self):
		self._strip_new_secrets()
		self._require_keys_for_enabled_sources()
		if self.repeat_window_days is None or self.repeat_window_days < 0:
			self.repeat_window_days = 30
		if self.meta_graph_version:
			self.meta_graph_version = self.meta_graph_version.strip()

	def _strip_new_secrets(self):
		# Pasted keys often carry a trailing space or newline. A saved key shows as asterisks;
		# leave that placeholder alone so saving the form does not overwrite the stored key.
		for field in PASSWORD_FIELDS:
			value = self.get(field)
			if value and not self.is_dummy_password(value):
				self.set(field, value.strip())

	def _require_keys_for_enabled_sources(self):
		for check, label, fields in SOURCE_REQUIREMENTS:
			if not self.get(check):
				continue
			missing = [self.meta.get_label(f) for f in fields if not self.get(f)]
			if missing:
				frappe.throw(
					_("Cannot switch on {0}: fill in {1} first.").format(label, ", ".join(missing)),
					title=_("Missing key"),
				)
