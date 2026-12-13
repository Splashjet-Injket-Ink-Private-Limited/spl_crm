"""One-off: fill the new ID fields of records saved before they existed.

Run once as the frappe user, after reload-doc of objective and campaign_maker:
    bench --site erp.splashjetink.com execute spl_crm.campaign_matching.fix_objective_ids.run
Safe to run again.
"""

import frappe


def run():
	frappe.db.sql("update `tabObjective` set objective_id = name where coalesce(objective_id,'') = ''")
	# the old `objective` column held the Objective's name (OBJ-00001); copy it to the new ID link, then fetch the text
	frappe.db.sql(
		"""update `tabCampaign Maker` c join `tabObjective` o on o.name = c.objective
		set c.objective_id = o.name, c.objective = o.objective where coalesce(c.objective_id,'') = ''"""
	)
	frappe.db.sql(
		"""update `tabCampaign Maker` c join `tabObjective` o on o.name = c.objective_id
		set c.objective = o.objective where coalesce(c.objective,'') != o.objective"""
	)
	frappe.db.commit()
	print("done")
