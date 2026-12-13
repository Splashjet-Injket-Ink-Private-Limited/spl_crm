// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

frappe.ui.form.on("Objective", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("New Campaign Maker"), () => {
			frappe.new_doc("Campaign Maker", { objective_id: frm.doc.name });
		});
	},
});
