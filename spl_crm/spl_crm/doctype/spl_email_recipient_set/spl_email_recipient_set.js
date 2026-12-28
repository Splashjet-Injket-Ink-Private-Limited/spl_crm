// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

frappe.ui.form.on("SPL Email Recipient Set", {
	refresh(frm) {
		frm.disable_form();
		frm.page.set_indicator(__("Locked"), "green");
		if (frm.is_new()) return;
		if (["System Manager", "Sales Manager", "Sales User"].some((r) => frappe.user_roles.includes(r))) {
			frm.add_custom_button(__("Create Email Campaign"), () => {
				frappe.prompt(
					{ fieldname: "title", fieldtype: "Data", label: __("Campaign title"), reqd: 1, default: frm.doc.title },
					(v) => frappe.call({
						method: "spl_crm.email_campaign.api.create_campaign_from_set",
						args: { recipient_set: frm.doc.name, title: v.title },
						freeze: true,
						freeze_message: __("Making the recipient list..."),
					}).then((r) => {
						const m = r.message || {};
						const t = m.totals || {};
						frappe.show_alert({ message: __("{0} people: {1} will get the email, {2} skipped, {3} unsubscribed since the Set was locked.", [t.total || 0, t.Pending || 0, t.Skipped || 0, t.Unsubscribed || 0]), indicator: "green" }, 10);
						frappe.set_route("Form", "SPL Email Campaign", m.name);
					}),
					__("Create Email Campaign"), __("Create"));
			}).addClass("btn-primary");
		}
		frappe.call({ method: "spl_crm.email_campaign.api.set_people", args: { recipient_set: frm.doc.name, limit: 500 } }).then((r) => {
			const esc = frappe.utils.escape_html;
			const rows = r.message || [];
			const more = frm.doc.included_count > rows.length ? `<p class="text-muted">${__("Showing the first {0} of {1}.", [rows.length, frm.doc.included_count])}</p>` : "";
			frm.fields_dict.people_html.$wrapper.html(`<div style="max-height:420px;overflow:auto"><table class="table table-sm"><thead><tr><th>${__("Name")}</th><th>${__("Party")}</th><th>${__("Email")}</th></tr></thead><tbody>${
				rows.map((x) => `<tr><td>${esc(x.party_name)}</td><td>${esc(x.party_type)} ${esc(x.party)}</td><td>${esc(x.email)}</td></tr>`).join("")
			}</tbody></table></div>${more}`);
		});
	},
});
