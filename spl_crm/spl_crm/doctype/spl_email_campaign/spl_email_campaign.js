// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

const EMC_COLORS = {
	Draft: "orange", "Pending Approval": "yellow", Scheduled: "blue", Running: "blue",
	Paused: "red", Completed: "green", Cancelled: "gray",
};
const EMC_ESC = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

frappe.ui.form.on("SPL Email Campaign", {
	setup(frm) {
		frm.set_query("email_account", () => ({ filters: { enable_outgoing: 1 } }));
	},

	refresh(frm) {
		const info = (frm.doc.__onload && frm.doc.__onload.email_info) || {};
		const status = frm.doc.status || "Draft";
		frm.page.set_indicator(__(status), EMC_COLORS[status] || "blue");
		emc_help(frm);
		emc_stats(frm);
		if (frm.is_new()) return;

		if (info.test_mode) {
			frm.dashboard.set_headline_alert(
				__("Test Mode is ON: only {0} will receive campaign emails; everyone else is marked Skipped.", [
					info.test_allowed && info.test_allowed.length ? EMC_ESC(info.test_allowed.join(", ")) : __("nobody (no allowed test addresses set)"),
				]),
				"orange"
			);
		}
		if (info.account_problem) frm.dashboard.add_comment(EMC_ESC(info.account_problem), "red", true);
		(info.account_notes || []).forEach((n) => frm.dashboard.add_comment(EMC_ESC(n), "yellow", true));
		if (frm.doc.pause_reason && status === "Paused") frm.dashboard.add_comment(EMC_ESC(frm.doc.pause_reason), "red", true);
		if (frm.doc.rejected_reason && status === "Draft") frm.dashboard.add_comment(__("Rejected: {0}", [EMC_ESC(frm.doc.rejected_reason)]), "red", true);

		if (status !== "Draft") {
			frm.disable_form();
			// read-only now: drop the "Not Saved" mark the email editor sets on load, so the form never offers a stale save
			if (frm.doc.__unsaved) { frm.doc.__unsaved = 0; frm.page.clear_indicator(); frm.page.set_indicator(__(status), EMC_COLORS[status] || "blue"); }
		}

		frm.add_custom_button(__("Recipients"), () => frappe.set_route("List", "SPL Email Campaign Recipient", { campaign: frm.doc.name }));

		if (["Draft", "Pending Approval"].includes(status)) {
			frm.add_custom_button(__("Preview"), () => emc_preview(frm), __("Email"));
			frm.add_custom_button(__("Send Test"), () => emc_send_test(frm), __("Email"));
		}
		const approver = !!info.is_approver;
		if (status === "Draft") {
			if (approver || !info.require_approval) {
				frm.add_custom_button(__("Approve & Send"), () => emc_send_dialog(frm, info, "approve")).addClass("btn-primary");
			} else {
				frm.add_custom_button(__("Send for Approval"), () => emc_send_dialog(frm, info, "submit")).addClass("btn-primary");
			}
			if (info.not_ready && info.not_ready.length) {
				frm.dashboard.add_comment(__("Before it can be approved: {0}", [info.not_ready.map((w) => __(w)).join(" ")]), "yellow", true);
			} else if (info.test_hint) {
				frm.dashboard.add_comment(emc_hint_text(info.test_hint), "blue", true);
			}
		} else if (status === "Pending Approval") {
			if (approver) {
				frm.add_custom_button(__("Approve & Send"), () => emc_send_dialog(frm, info, "approve")).addClass("btn-primary");
				frm.add_custom_button(__("Reject"), () => emc_reject(frm), __("Status"));
			}
			frm.add_custom_button(__("Back to Draft"), () => emc_act(frm, "withdraw", __("Take this campaign back to Draft?")), __("Status"));
		} else if (["Scheduled", "Running"].includes(status)) {
			frm.add_custom_button(__("Pause"), () => emc_act(frm, "pause", __("Pause sending? Nobody new is emailed until it is resumed.")), __("Status"));
		} else if (status === "Paused" && approver) {
			frm.add_custom_button(__("Resume"), () => emc_act(frm, "resume", __("Resume sending?"))).addClass("btn-primary");
		}
		if (approver && !["Completed", "Cancelled"].includes(status)) {
			frm.add_custom_button(__("Cancel Campaign"), () => emc_act(frm, "cancel", __("Cancel this campaign for good? People not emailed yet will never be.")), __("Status"));
		}
		if (["Scheduled", "Running"].includes(status)) {
			// totals change every minute while sending
			clearTimeout(frm._emc_timer);
			frm._emc_timer = setTimeout(() => { if (cur_frm === frm && !emc_has_edits(frm)) frm.reload_doc(); }, 15000);
		}
	},

	email_template(frm) {
		if (!frm.doc.email_template) return;
		frappe.db.get_doc("Email Template", frm.doc.email_template).then((t) => {
			const fill = () => {
				frm.set_value("subject", t.subject || "");
				frm.set_value("message", (t.use_html ? t.response_html : t.response) || "");
			};
			if ((frm.doc.subject || frm.doc.message) && frm.doc.message !== "<div><p><br></p></div>") {
				frappe.confirm(__("Replace the subject and email with the template's?"), fill);
			} else fill();
		});
	},
});

function emc_people(n) {
	return n === 1 ? __("1 person") : __("{0} people", [n]);
}

function emc_has_edits(frm) {
	return frm.is_dirty() && ["Draft", undefined, null, ""].includes(frm.doc.status);
}

function emc_hint_text(hint) {
	return hint === "changed"
		? __("Suggestion: the email changed since your last test. Check it with Email → Preview, or Email → Send Test to yourself.")
		: __("Suggestion: before sending, check the email with Email → Preview, or Email → Send Test to yourself.");
}

// One dialog for Approve / Send for Approval: choose Send Now or Schedule; Preview and Send Test are suggested, not required.
function emc_send_dialog(frm, form_info, action) {
	const open = () => frm.call({ method: "send_state", doc: frm.doc }).then((r) => build(Object.assign({}, form_info, r.message || {})));
	const build = (info) => {
		const h = info.hours || [9, 21];
		const hours = h[0] === h[1] ? __("any time of day") : __("between {0}:00 and {1}:00", [h[0], h[1]]);
		const hint = info.test_hint && !(info.not_ready || []).length
			? `<div class="alert alert-info" style="margin-bottom:10px">${emc_hint_text(info.test_hint)}
				<div style="margin-top:8px"><button class="btn btn-xs btn-default emc-d-preview">${__("Preview")}</button>
				<button class="btn btn-xs btn-default emc-d-test">${__("Send Test to Myself")}</button></div></div>`
			: "";
		// Test Mode is mentioned only when it is ON (then customers would get nothing, which must be visible)
		const allowed = EMC_ESC((info.test_allowed || []).join(", ") || __("the allowed test addresses"));
		const mode = info.test_mode ? `<b>${__("Test Mode is ON: only {0} get the email.", [allowed])}</b>` : "";
		const d = new frappe.ui.Dialog({
			title: action === "approve" ? __("Approve & Send") : __("Send for Approval"),
			fields: [
				{ fieldtype: "HTML", fieldname: "info" },
				{ fieldtype: "Select", fieldname: "when", label: __("When to send"), reqd: 1,
					options: [{ value: "now", label: __("Send now") }, { value: "later", label: __("Schedule for later") }],
					default: frm.doc.send_mode === "Later" ? "later" : "now" },
				{ fieldtype: "Datetime", fieldname: "start_at", label: __("Send at"), default: frm.doc.start_at,
					depends_on: "eval:doc.when=='later'", mandatory_depends_on: "eval:doc.when=='later'" },
				{ fieldtype: "HTML", fieldname: "pace" },
			],
			primary_action_label: action === "approve" ? __("Approve & Send") : __("Send for Approval"),
			primary_action(v) {
				// this dialog is the one confirmation: no second Yes/No box
				d.get_primary_btn().prop("disabled", true);
				frm.call({ method: "act", doc: frm.doc, args: { action, when: v.when, start_at: v.when === "later" ? v.start_at : null } })
					.then(() => { d.hide(); frm.reload_doc(); })
					.always(() => d.get_primary_btn().prop("disabled", false));
			},
		});
		d.fields_dict.info.$wrapper.html(`${hint}<p>${(info.pending ?? frm.doc.c_pending ?? 0) === 1 ? __("1 person is waiting.") : __("{0} people are waiting.", [info.pending ?? frm.doc.c_pending ?? 0])} ${mode}</p>`);
		const pace = () => {
			if (action === "approve") d.get_primary_btn().text(d.get_value("when") === "later" ? __("Approve & Schedule") : __("Approve & Send Now"));
			d.fields_dict.pace.$wrapper.html(`<div class="text-muted small">${
			d.get_value("when") === "later"
				? __("Starts at the chosen time, {0} emails a minute, {1}; at most {2} a day.", [frm.doc.speed_per_minute, hours, frm.doc.daily_limit])
				: __("Everyone is emailed straight away; at most {0} a day (the rest continue tomorrow). This cannot be undone.", [frm.doc.daily_limit])
		}</div>`);
		};
		d.fields_dict.when.$input.on("change", pace);
		pace();
		d.$wrapper.find(".emc-d-preview").on("click", () => emc_preview(frm));
		d.$wrapper.find(".emc-d-test").on("click", () => emc_send_test(frm));
		d.show();
	};
	if (emc_has_edits(frm)) frm.save().then(open);
	else open();
}

function emc_act(frm, action, message) {
	const go = () => frappe.confirm(message, () =>
		frm.call({ method: "act", doc: frm.doc, args: { action } }).then(() => frm.reload_doc())
	);
	if (emc_has_edits(frm)) frm.save().then(go);
	else go();
}

function emc_reject(frm) {
	frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Why is it rejected?"), reqd: 1 }, (v) =>
		frm.call({ method: "act", doc: frm.doc, args: { action: "reject", reason: v.reason } }).then(() => frm.reload_doc()),
		__("Reject"), __("Reject"));
}

function emc_preview(frm) {
	const go = () => frm.call({ method: "preview", doc: frm.doc }).then((r) => {
		const m = r.message || {};
		const d = new frappe.ui.Dialog({ title: __("Preview"), size: "extra-large" });
		d.$body.html(`
			<div class="text-muted small">${__("As {0} would see it ({1})", [EMC_ESC(m.party_name || ""), EMC_ESC(m.to || "")])}</div>
			<h4 style="margin:10px 0">${EMC_ESC(m.subject)}</h4>
			<iframe class="emc-preview" sandbox="" style="width:100%;height:60vh;border:1px solid var(--border-color);border-radius:6px;background:#fff"></iframe>`);
		d.show();
		d.$body.find("iframe.emc-preview")[0].srcdoc = m.html || "";  // sandboxed: no scripts, no access to the desk
	});
	if (emc_has_edits(frm)) frm.save().then(go);
	else go();
}

function emc_send_test(frm) {
	const go = () => frappe.prompt(
		{ fieldname: "emails", fieldtype: "Small Text", label: __("Send a test to"), reqd: 1, default: frappe.session.user_email,
			description: __("Up to 5 addresses. The subject starts with [TEST]. Placeholders are filled with the first recipient.") },
		(v) => frm.call({ method: "send_test", doc: frm.doc, args: { emails: v.emails }, freeze: true }).then((r) => {
			const m = r.message || {};
			frappe.show_alert({ message: __("Test queued for {0}. Check the Email Queue if it does not arrive.", [EMC_ESC((m.sent_to || []).join(", "))]), indicator: "green" });
			frm.reload_doc();
		}),
		__("Send Test"), __("Send"));
	if (emc_has_edits(frm)) frm.save().then(go);
	else go();
}

function emc_help(frm) {
	const f = frm.get_field("placeholders_help");
	if (!f) return;
	f.$wrapper.html(`<div class="text-muted small" style="margin:-6px 0 12px">
		${__("Placeholders you can type in the subject or email")}:
		<code>{{ party_name }}</code> <code>{{ first_name }}</code> <code>{{ email }}</code> <code>{{ campaign }}</code>
		&middot; ${__("any field of the Lead / Customer / Enquiry")}: <code>{{ doc.territory }}</code>.
		${__("An unsubscribe link is added under every email.")}</div>`);
}

function emc_stats(frm) {
	const f = frm.get_field("stats_html");
	if (!f) return;
	const d = frm.doc;
	const total = d.c_total || 0;
	const parts = [
		["Sent", d.c_sent, "var(--green-500)"], ["Queued", d.c_queued, "var(--blue-400)"], ["Pending", d.c_pending, "var(--gray-400)"],
		["Failed", d.c_failed, "var(--red-500)"], ["Skipped", d.c_skipped, "var(--orange-400)"], ["Unsubscribed", d.c_unsubscribed, "var(--gray-600)"],
	];
	const bar = total ? parts.filter((p) => p[1]).map((p) => `<div title="${__(p[0])}: ${p[1]}" style="width:${(100 * p[1]) / total}%;background:${p[2]}"></div>`).join("") : "";
	const nums = parts.map((p) => `<div style="min-width:90px"><div class="text-muted small">${__(p[0])}</div><div style="font-size:18px;font-weight:600">${p[1] || 0}</div></div>`).join("");
	f.$wrapper.html(frm.is_new() ? "" : `
		<div style="display:flex;gap:16px;flex-wrap:wrap;margin-bottom:8px">
			<div style="min-width:90px"><div class="text-muted small">${__("Recipients")}</div><div style="font-size:18px;font-weight:600">${total}</div></div>${nums}
		</div>
		<div style="display:flex;height:8px;border-radius:4px;overflow:hidden;background:var(--gray-100)">${bar}</div>`);
}
