# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from spl_crm.email_campaign import rules


class SPLEmailSettings(Document):
	def validate(self):
		ok, bad = rules.parse_addresses(self.test_allowed_emails)
		if bad:
			frappe.throw(_("Not valid test addresses: {0}").format(", ".join(frappe.utils.escape_html(b) for b in bad)))
		self.test_allowed_emails = "\n".join(ok)
		for f in ("hours_start", "hours_end"):
			if not 0 <= int(self.get(f) or 0) <= 23:
				frappe.throw(_("{0} must be between 0 and 23.").format(self.meta.get_label(f)))
		if self.default_speed and not 1 <= int(self.default_speed) <= rules.MAX_SPEED:
			frappe.throw(_("Emails per Minute must be between 1 and {0}.").format(rules.MAX_SPEED))
		if self.test_mode and not ok:
			frappe.msgprint(_("Test Mode is on with no allowed addresses: campaigns will skip everyone."), indicator="orange", alert=True)
		if not self.test_mode:
			frappe.msgprint(_("Test Mode is OFF: approved campaigns email real customers."), indicator="red", alert=True)
