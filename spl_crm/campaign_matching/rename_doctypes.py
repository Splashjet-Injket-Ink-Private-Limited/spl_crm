"""One-off: rename the three Campaign Matching DocTypes in the database to Campaign Maker.

Run once as the frappe user, BEFORE reload-doc (the files in the app are already renamed):
    bench --site erp.splashjetink.com execute spl_crm.campaign_matching.rename_doctypes.run
Tables, records (CM000001...), links and permissions move with the DocType. Safe to run again.
"""

import frappe

NAMES = (
	("Campaign Matching Result", "Campaign Maker Result"),
	("Campaign Matching History", "Campaign Maker History"),
	("Campaign Matching", "Campaign Maker"),
)


def run():
	frappe.flags.in_patch = True  # the app's folders and files are already renamed: do not move them again
	for old, new in NAMES:
		if frappe.db.exists("DocType", old) and not frappe.db.exists("DocType", new):
			frappe.rename_doc("DocType", old, new, force=True)
			print(f"renamed {old} -> {new}")
		else:
			print(f"skipped {old}")
	frappe.db.commit()
	frappe.clear_cache()
