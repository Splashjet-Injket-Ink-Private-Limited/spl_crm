// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

frappe.ui.form.on("Enquiry Integration Settings", {
	refresh(frm) {
		frm.set_intro(
			__("Every source is off until ticked. Unticking a source stops it immediately; no enquiry is deleted."),
			"blue"
		);
		if (frm.doc.enable_meta && !frm.is_dirty()) {
			frm.add_custom_button(__("Import past Meta leads"), () => {
				frappe.prompt(
					[
						{
							fieldname: "from_date",
							fieldtype: "Date",
							label: __("Leads submitted on or after"),
							reqd: 1,
							default: frappe.datetime.add_days(frappe.datetime.get_today(), -90),
						},
						{
							fieldname: "page_id",
							fieldtype: "Data",
							label: __("Facebook Page ID"),
							reqd: 1,
							default: "464833870303758",
							description: __("Splashjet Inkjet Ink Private Limited = 464833870303758"),
						},
					],
					(v) =>
						frappe
							.call({ method: "spl_crm.integrations.meta.import_past_leads", args: v })
							.then(() =>
								frappe.msgprint({
									title: __("Meta lead import started"),
									indicator: "blue",
									message: __(
										"Importing in the background. Each lead keeps its original date and time; leads already in Enquiry and Meta test leads are skipped. You will get a message here when it finishes, and a summary in Integration Request (SPL CRM: Meta Lead Ads)."
									),
								})
							),
					__("Import past Meta leads"),
					__("Start import")
				);
			});
		}
	},
});
