# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class SPLEmailRecipientSet(Document):
	"""A locked list of people to email. Written only by spl_crm.email_campaign.audience.create_set."""

	def validate(self):
		if not self.is_new() and not self.flags.ignore_set_lock:
			frappe.throw(_("A locked Set cannot be changed. Make a new Set instead."))

	def on_trash(self):
		used = frappe.db.get_value("SPL Email Campaign", {"recipient_set": self.name}, "name")
		if used:
			frappe.throw(_("Email Campaign {0} was made from this Set, so it cannot be deleted.").format(used))
		frappe.db.delete("SPL Email Recipient Set Member", {"recipient_set": self.name})
