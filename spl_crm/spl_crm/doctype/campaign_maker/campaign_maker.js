// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

const CM_COLORS = { Draft: "orange", Locked: "green", Closed: "gray" };

frappe.ui.form.on("Campaign Maker", {
	refresh(frm) {
		frm.set_intro(
			__("AND keywords are all required. OR keywords are optional and only raise the match %. Put NOT in front of a word to leave those parties out (canon, jaipur, not india). Whole words only: canon never finds cannon."),
			"blue"
		);
		if (frm.is_new()) return;
		const status = frm.doc.status || "Draft";
		frm.page.set_indicator(__(status), CM_COLORS[status] || "blue");
		const manager = frappe.user_roles.includes("System Manager") || frappe.session.user === "Administrator";
		const results = frm.doc.results || [];
		const grid = frm.fields_dict.results && frm.fields_dict.results.grid;
		if (grid) {
			// show only the columns this campaign type uses
			const email = frm.doc.campaign_type === "Email";
			if (frm._cm_columns !== email) {  // only when the type changed: resetting a big grid is slow
				frm._cm_columns = email;
				for (const [fn, show] of [["email", email], ["mobile_no", !email], ["whatsapp_no", !email]]) {
					grid.update_docfield_property(fn, "hidden", show ? 0 : 1);
				}
				grid.reset_grid();
			}
			// the list comes from Run: rows are not added or deleted by hand, only un-picked
			grid.cannot_add_rows = true;
			grid.cannot_delete_rows = true;
			grid.wrapper.find(".grid-add-row, .grid-remove-rows, .grid-remove-all-rows").hide();
		}

		if (status === "Draft") {
			frm.add_custom_button(__("Run"), () => run(frm)).addClass("btn-primary");
			if (results.length) {
				frm.add_custom_button(__("Lock Campaign"), () => open_campaign(frm), __("Status"));
			}
		} else {
			frm.disable_form();
			if (status === "Locked") {
				frm.add_custom_button(__("Close Campaign"), () => change_status(frm, "Closed", __("Close this Campaign Maker? Its parties will be offered again to other Campaign Makers of the same Objective.")), __("Status"));
				if (manager) frm.add_custom_button(__("Back to Draft"), () => change_status(frm, "Draft", __("Move back to Draft? The parties are released until you lock it again.")), __("Status"));
			} else if (manager) {
				frm.add_custom_button(__("Lock Again"), () => change_status(frm, "Locked", __("Lock this Campaign Maker again? Its picked parties are locked again.")), __("Status"));
			}
		}

		if (frm.doc.last_run_on) {
			const picked = results.filter((r) => r.picked).length;
			frm.dashboard.add_comment(
				__("Last run {0}: {1} parties matched, {2} listed ({3} picked), {4} skipped as already picked in this Objective, {5} without {6}. {7}", [
					frappe.datetime.str_to_user(frm.doc.last_run_on),
					frm.doc.total_matches,
					results.length,
					picked,
					frm.doc.skipped_count || 0,
					frm.doc.no_contact_count || 0,
					frm.doc.campaign_type === "Email" ? __("an email") : __("a WhatsApp or mobile number"),
					frm.doc.module_summary ? __("By module: ") + frappe.utils.escape_html(frm.doc.module_summary) : "",
				]),
				"green",
				true
			);
		}
	},
});

function run(frm) {
	const call = () => {
		frappe.show_progress(__("Searching"), 50, 100, __("Looking for the keywords..."));
		frm.call({ method: "run", doc: frm.doc, freeze: false })
			.then((r) => {
				frappe.hide_progress();
				const m = r.message || {};
				frappe.show_alert({
					message: __("{0} parties matched in {1} s ({2} listed, {3} skipped as already picked, {4} left out because their type is not ticked, {5} removed by NOT).", [m.total, m.seconds, m.shown, m.skipped, m.left_out || 0, m.not_removed || 0]),
					indicator: "green",
				});
				frm.reload_doc();
			})
			.catch(() => frappe.hide_progress());
	};
	if (frm.is_dirty()) frm.save().then(call);
	else call();
}

function open_campaign(frm) {
	const go = () => {
		const picked = (frm.doc.results || []).filter((r) => r.picked).length;
		change_status(
			frm,
			"Locked",
			__("Lock this Campaign Maker? The {0} picked parties are locked for Objective {1} until you close it. Untick the ones you do not want first.", [picked, frm.doc.objective_id])
		);
	};
	if (frm.is_dirty()) frm.save().then(go);
	else go();
}

function change_status(frm, status, message) {
	frappe.confirm(message, () => {
		frm.call({ method: "change_status", doc: frm.doc, args: { status } }).then((r) => {
			const m = r.message || {};
			if (m.dropped) {
				frappe.msgprint(__("{0} parties were already picked by another Locked Campaign Maker of this campaign and were left out. {1} remain picked.", [m.dropped, m.picked]));
			}
			frm.reload_doc();
		});
	});
}

