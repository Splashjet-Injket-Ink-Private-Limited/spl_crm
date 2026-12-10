// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

frappe.ui.form.on("Enquiry Integration Settings", {
	refresh(frm) {
		frm.set_intro(
			__("Every source is off until ticked. Unticking a source stops it immediately; no enquiry is deleted."),
			"blue"
		);
	},
});
