// Copyright (c) 2026, Splashjet Ink and contributors
// For license information, please see license.txt

const CM_COLORS = { Draft: "orange", Locked: "green", Closed: "gray" };

frappe.ui.form.on("Campaign Maker", {
	refresh(frm) {
		frm.set_intro(
			__("Default: AND keywords are all required, OR keywords are optional and only raise the match %. Set \"Relation between the two boxes\" to AND when a party must also have at least one OR word. Put NOT in front of a word to leave those parties out (canon, jaipur, not india). Whole words only: canon never finds cannon.") + " " + __("In the AND box, words inside a bracket mean any one of them is enough: (Assam, Tripura), xerox.") + " " + __("pri% finds words that start with pri, %pri% words that have pri anywhere (3 letters or more)."),
			"blue"
		);
		if (frm.is_new()) {
			// the form is reused between records: drop the list of the one viewed before (and any reply still on its way)
			frm._cm = null;
			frm.fields_dict.results_view.$wrapper.empty();
			return;
		}
		const status = frm.doc.status || "Draft";
		frm.page.set_indicator(__(status), CM_COLORS[status] || "blue");
		const manager = frappe.user_roles.includes("System Manager") || frappe.session.user === "Administrator";
		const counts = (frm.doc.__onload && frm.doc.__onload.result_counts) || { total: 0, picked: 0 };
		render_results(frm, status === "Draft");

		if (status === "Draft") {
			frm.add_custom_button(__("Run"), () => run(frm)).addClass("btn-primary");
			if (counts.total) {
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

		if (status === "Locked" && frm.doc.campaign_type === "Email" && ["System Manager", "Sales Manager", "Sales User"].some((r) => frappe.user_roles.includes(r))) {
			frm.add_custom_button(__("Create Email Set"), () => create_email_set(frm), __("Actions"));
			show_email_campaigns(frm);
		}

		if (frm.doc.last_run_on) {
			const st = frm._cm || {};
			const listed = st.total != null ? st.total : counts.total;
			const picked = st.picked != null ? st.picked : counts.picked;
			frm.dashboard.add_comment(
				__("Last run {0}: {1} parties matched, {2} listed ({3} picked), {4} skipped as already picked in this Objective, {5} without {6}. {7}", [
					frappe.datetime.str_to_user(frm.doc.last_run_on),
					frm.doc.total_matches,
					listed,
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

// ---- Email campaign from the picked parties (spl_crm.email_campaign) ---------------------------------------------------

function create_email_set(frm) {
	if (frm.is_dirty()) return frappe.msgprint(__("Save the form first, so the picked people are the saved ones."));
	frappe.call({ method: "spl_crm.email_campaign.api.review_set", args: { campaign_maker: frm.doc.name }, freeze: true, freeze_message: __("Checking the email addresses...") }).then((r) => {
		const rows = r.message || [];
		const esc = frappe.utils.escape_html;
		const ok = rows.filter((x) => x.status === "Pending");
		const left = rows.filter((x) => x.status !== "Pending");
		const d = new frappe.ui.Dialog({
			title: __("Create Email Set"),
			size: "large",
			fields: [
				{ fieldname: "title", fieldtype: "Data", label: __("Set title"), reqd: 1, default: frm.doc.title },
				{ fieldname: "summary", fieldtype: "HTML" },
			],
			primary_action_label: __("Confirm and lock this Set"),
			primary_action(v) {
				const keep = d.$wrapper.find(".es-pick:checked").map((i, el) => $(el).data("key")).get();
				if (!keep.length) return frappe.msgprint(__("Tick at least one person."));
				frappe.confirm(__("Lock a Set of {0} people? A locked Set cannot be changed.", [keep.length]), () => {
					frappe.call({ method: "spl_crm.email_campaign.api.create_set", args: { campaign_maker: frm.doc.name, title: v.title, keep }, freeze: true }).then((res) => {
						d.hide();
						frappe.show_alert({ message: __("Set {0} is locked.", [res.message.name]), indicator: "green" }, 6);
						frappe.set_route("Form", "SPL Email Recipient Set", res.message.name);
					});
				});
			},
		});
		const line = (x, box) => `<tr><td style="width:30px">${box ? `<input type="checkbox" class="es-pick" data-key="${esc(x.key)}" checked>` : ""}</td>
			<td>${esc(x.party_name || x.party)}<div class="text-muted small">${esc(x.party_type)} ${esc(x.party)}</div></td><td>${esc(x.email)}</td>
			<td>${box ? "" : `<span class="indicator-pill orange">${esc(x.reason)}</span>`}</td></tr>`;
		d.fields_dict.summary.$wrapper.html(`
			<p><b>${ok.length}</b> ${__("will be emailed")}, <b>${left.length}</b> ${__("left out")}. ${__("Untick anyone you do not want in the Set.")}</p>
			<div style="max-height:380px;overflow:auto"><table class="table table-sm"><tbody>${ok.map((x) => line(x, true)).join("")}${left.map((x) => line(x, false)).join("")}</tbody></table></div>`);
		d.show();
	});
}

function show_email_campaigns(frm) {
	frappe.call({ method: "spl_crm.email_campaign.api.campaigns_for", args: { campaign_maker: frm.doc.name } }).then((r) => {
		const m = r.message || {};
		if (cur_frm !== frm) return;
		const esc = frappe.utils.escape_html;
		const sets = (m.sets || []).map((c) => `<a href="/app/spl-email-recipient-set/${encodeURIComponent(c.name)}">${esc(c.title || c.name)}</a> (${c.included_count || 0} ${__("people")})`);
		const camps = (m.campaigns || []).map((c) => `<a href="/app/spl-email-campaign/${encodeURIComponent(c.name)}">${esc(c.title || c.name)}</a> (${esc(__(c.status))}, ${c.c_sent || 0}/${c.c_total || 0} ${__("sent")})`);
		if (sets.length) frm.dashboard.add_comment(__("Email Sets from this list: {0}", [sets.join(", ")]), "blue", true);
		if (camps.length) frm.dashboard.add_comment(__("Email campaigns from this list: {0}", [camps.join(", ")]), "blue", true);
	});
}

function run(frm) {
	const call = () => {
		frappe.show_progress(__("Searching"), 50, 100, __("Looking for the keywords..."));
		frm.call({ method: "run", doc: frm.doc, freeze: false })
			.then((r) => {
				frappe.hide_progress();
				frm._cm = null;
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
		const picked = frm._cm && frm._cm.picked != null ? frm._cm.picked : ((frm.doc.__onload || {}).result_counts || {}).picked || 0;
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
			frm._cm = null;
			frm.reload_doc();
		});
	});
}



// ---- the result list: read and ticked one page at a time (the rows are not part of the form) --------------------

const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

function render_results(frm, editable) {
	const wrap = frm.fields_dict.results_view && frm.fields_dict.results_view.$wrapper;
	if (!wrap) return;
	if (!frm._cm || frm._cm.name !== frm.doc.name) {
		frm._cm = { name: frm.doc.name, page: 1, size: 50, search: "", filter: "All", total: null, picked: null, token: 0 };
	}
	const st = frm._cm;
	st.editable = editable;
	const email = frm.doc.campaign_type === "Email";
	st.email = email;
	wrap.empty();
	if (!frm.doc.last_run_on) {
		wrap.html(`<p class="text-muted">${__("Nothing yet. Fill in the keywords and press Run.")}</p>`);
		return;
	}
	wrap.html(`
		<div class="cm-results">
			<div class="cm-bar" style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px">
				<input type="search" class="form-control input-sm cm-search" style="max-width:260px" placeholder="${esc(__("Search these results"))}">
				<select class="form-control input-sm cm-filter" style="max-width:130px">
					<option value="All">${__("All")}</option>
					<option value="Picked">${__("Picked")}</option>
					<option value="Not picked">${__("Not picked")}</option>
				</select>
				<span class="cm-summary text-muted"></span>
				<span class="cm-bulk" style="margin-left:auto"></span>
			</div>
			<div class="cm-table-wrap" style="overflow-x:auto"></div>
			<div class="cm-pager" style="display:flex;gap:8px;align-items:center;margin-top:8px">
				<button class="btn btn-xs btn-default cm-prev">${__("Previous")}</button>
				<span class="cm-page text-muted"></span>
				<button class="btn btn-xs btn-default cm-next">${__("Next")}</button>
				<select class="form-control input-sm cm-size" style="max-width:90px;margin-left:auto">
					${[10, 25, 50, 100, 200].map((n) => `<option value="${n}">${n} / ${__("page")}</option>`).join("")}
				</select>
			</div>
		</div>`);
	const $ = (sel) => wrap.find(sel);
	$(".cm-search").val(st.search).on("input", frappe.utils.debounce((e) => {
		st.search = e.target.value;
		st.page = 1;
		load_results(frm);
	}, 350));
	$(".cm-filter").val(st.filter).on("change", (e) => { st.filter = e.target.value; st.page = 1; load_results(frm); });
	$(".cm-size").val(String(st.size)).on("change", (e) => { st.size = parseInt(e.target.value, 10) || 50; st.page = 1; load_results(frm); });
	$(".cm-prev").on("click", () => { if (st.page > 1) { st.page -= 1; load_results(frm); } });
	$(".cm-next").on("click", () => { if (st.page < st.pages) { st.page += 1; load_results(frm); } });
	load_results(frm);
}

function load_results(frm) {
	const st = frm._cm;
	const wrap = frm.fields_dict.results_view.$wrapper;
	const token = ++st.token;
	wrap.find(".cm-table-wrap").css("opacity", 0.5);
	frappe.call({
		method: "spl_crm.spl_crm.doctype.campaign_maker.campaign_maker.get_results",
		args: { name: frm.doc.name, page: st.page, page_size: st.size, search: st.search, picked: st.filter },
	}).then((r) => {
		if (token !== st.token || frm._cm !== st) return; // a newer request or another document took over
		const d = r.message || {};
		st.page = d.page;
		st.pages = d.pages;
		st.total = d.total;
		st.picked = d.picked;
		st.matching = d.matching;
		paint_results(frm, d);
	}).catch(() => wrap.find(".cm-table-wrap").css("opacity", 1));
}

function paint_results(frm, d) {
	const st = frm._cm;
	const wrap = frm.fields_dict.results_view.$wrapper;
	const email = st.email;
	const contact = email ? [["email", __("Email")]] : [["mobile_no", __("Mobile")], ["whatsapp_no", __("WhatsApp")]];
	const head = `<tr>
		<th style="width:36px">${__("Pick")}</th><th>${__("Party")}</th>
		${contact.map(([, l]) => `<th>${l}</th>`).join("")}
		<th>${__("Match")}</th><th>${__("Words found")}</th><th>${__("Missing")}</th><th>${__("Matched in")}</th></tr>`;
	const body = (d.rows || []).map((r) => {
		const link = frappe.utils.get_form_link(r.party_type, r.party);
		return `<tr data-row="${esc(r.name)}">
			<td><input type="checkbox" class="cm-pick" ${r.picked ? "checked" : ""} ${st.editable ? "" : "disabled"}></td>
			<td><span class="text-muted">${esc(r.party_type)}</span> <a href="${esc(link)}" target="_blank">${esc(r.party)}</a><br>${esc(r.party_name)}</td>
			${contact.map(([f]) => `<td>${esc(r[f])}</td>`).join("")}
			<td>${Math.round(r.match_percent || 0)}% <span class="text-muted">(${r.matched_count}/${r.total_count})</span></td>
			<td>${esc(r.words_found)}</td><td class="text-muted">${esc(r.words_missing)}</td>
			<td title="${esc(r.snippet)}">${esc(r.matched_in)}</td></tr>`;
	}).join("");
	wrap.find(".cm-table-wrap").css("opacity", 1).html(
		`<table class="table table-bordered table-sm" style="margin:0"><thead>${head}</thead><tbody>${
			body || `<tr><td colspan="${5 + contact.length}" class="text-muted text-center">${__("No rows")}</td></tr>`
		}</tbody></table>`
	);
	const first = d.matching ? (d.page - 1) * d.page_size + 1 : 0;
	const last = Math.min(d.matching, d.page * d.page_size);
	wrap.find(".cm-page").text(__("Page {0} of {1} · rows {2}-{3} of {4}", [d.page, d.pages, first, last, d.matching]));
	wrap.find(".cm-prev").prop("disabled", d.page <= 1);
	wrap.find(".cm-next").prop("disabled", d.page >= d.pages);
	paint_summary(frm);
	wrap.find(".cm-pick").on("change", (e) => {
		const box = e.target;
		const row = $(box).closest("tr").attr("data-row");
		frappe.call({
			method: "spl_crm.spl_crm.doctype.campaign_maker.campaign_maker.set_picked",
			args: { name: frm.doc.name, row, picked: box.checked ? 1 : 0 },
		}).then((r) => {
			st.total = r.message.total;
			st.picked = r.message.picked;
			paint_summary(frm);
		}).catch(() => { box.checked = !box.checked; });
	});
}

function paint_summary(frm) {
	const st = frm._cm;
	const wrap = frm.fields_dict.results_view.$wrapper;
	wrap.find(".cm-summary").text(__("{0} listed, {1} picked", [st.total, st.picked]));
	const bulk = wrap.find(".cm-bulk").empty();
	if (!st.editable) return;
	const scope = st.search || st.filter !== "All" ? __("shown") : __("all");
	for (const [label, value] of [[__("Pick {0}", [scope]), 1], [__("Unpick {0}", [scope]), 0]]) {
		$(`<button class="btn btn-xs btn-default" style="margin-left:6px">${esc(label)}</button>`).appendTo(bulk).on("click", () => {
			frappe.confirm(__("{0} ({1} parties, all pages)?", [label, st.matching]), () => {
				frappe.call({
					method: "spl_crm.spl_crm.doctype.campaign_maker.campaign_maker.set_picked_all",
					args: { name: frm.doc.name, picked: value, search: st.search, filter: st.filter },
				}).then(() => load_results(frm));
			});
		});
	}
}
