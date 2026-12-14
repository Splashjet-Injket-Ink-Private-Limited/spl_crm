# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class Objective(Document):
	"""A goal (for example "Canon printer buyers in Rajasthan") that one or more Campaign Maker lists work towards.

	The list of Campaign Makers is filled by Campaign Maker itself (see sync_matching); nobody types rows here.
	"""

	def after_insert(self):
		self.db_set("objective_id", self.name, update_modified=False)


def sync_matching(cm, old_objective=None):
	"""Make the Objective's list show this Campaign Maker (called from Campaign Maker on_update / on_trash)."""
	if old_objective and old_objective != cm.objective_id:
		remove_matching(old_objective, cm.name)
	if not cm.objective_id or not frappe.db.exists("Objective", cm.objective_id):
		return
	obj = frappe.get_doc("Objective", cm.objective_id)
	from spl_crm.spl_crm.doctype.campaign_maker.campaign_maker import result_counts

	picked = result_counts(cm.name)["picked"]  # the form does not carry the result rows
	values = {
		"campaign_type": cm.campaign_type,
		"status": cm.status,
		"total_matches": cm.total_matches or 0,
		"picked_count": picked,
	}
	row = next((r for r in obj.matchings if r.campaign_maker == cm.name), None)
	if row is None:
		obj.append("matchings", {"campaign_maker": cm.name, **values})
	elif any(row.get(k) != v for k, v in values.items()):
		row.update(values)
	else:
		return
	obj.flags.ignore_permissions = True
	obj.save()


def remove_matching(objective, cm_name):
	if not objective or not frappe.db.exists("Objective", objective):
		return
	obj = frappe.get_doc("Objective", objective)
	keep = [r for r in obj.matchings if r.campaign_maker != cm_name]
	if len(keep) != len(obj.matchings):
		obj.set("matchings", keep)
		obj.flags.ignore_permissions = True
		obj.save()

