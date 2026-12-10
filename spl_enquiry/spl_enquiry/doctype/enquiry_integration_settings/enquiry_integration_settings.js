// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

frappe.ui.form.on("Enquiry Integration Settings", {
	refresh(frm) {
		frm.set_intro(
			__("Every source is off until ticked. Unticking a source stops it immediately; no enquiry is deleted."),
			"blue"
		);
		if (frm.doc.enable_meta && !frm.is_dirty()) {
			frm.add_custom_button(__("Fetch past Meta leads"), () => {
				frappe.prompt(
					{ fieldname: "days", fieldtype: "Int", label: __("Days back (1-90)"), default: 7, reqd: 1 },
					(v) =>
						frappe
							.call({ method: "spl_enquiry.integrations.meta.backfill", args: { days: v.days } })
							.then((r) =>
								frappe.show_alert({
									message: __("Fetching Meta leads from the last {0} days in the background. Leads already saved are skipped.", [r.message.days]),
									indicator: "green",
								})
							),
					__("Fetch past Meta leads")
				);
			});
		}
	},
});
