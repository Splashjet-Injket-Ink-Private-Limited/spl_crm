# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from spl_crm.campaign_matching import brackets, contacts, rules
from spl_crm.campaign_matching import sources as S
from spl_crm.campaign_matching import tokenizer as tk

MODULE_CHECKS = (
	("check_lead", S.LEAD),
	("check_customer", S.CUSTOMER),
	("check_quotation", S.QUOTATION),
	("check_opportunity", S.OPPORTUNITY),
	("check_enquiry", S.ENQUIRY),
	("also_address", S.ADDRESS),
	("also_contact", S.CONTACT),
	("also_notes", S.NOTES),
	("also_calls", S.CALLS),
)
MAX_ROWS = 5000
# once a Campaign Maker is Locked or Closed these cannot change (go back to Draft first, System Manager only)
FROZEN = ("objective_id", "campaign_type", "and_keywords", "or_keywords", "box_relation", "max_results", "skip_picked") + tuple(f for f, _b in MODULE_CHECKS)


RESULTS = "Campaign Maker Result"
PAGE_SIZES = (10, 25, 50, 100, 200)


def result_counts(name):
	"""(listed, picked) rows of one Campaign Maker, straight from the database."""
	if not name:
		return {"total": 0, "picked": 0}
	total, picked = frappe.db.sql(
		"select count(*), coalesce(sum(picked), 0) from `tabCampaign Maker Result` where parent = %s and parenttype = 'Campaign Maker' and parentfield = 'results'",
		(name,),
	)[0]
	return {"total": int(total), "picked": int(picked)}


def _is_manager():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


class CampaignMaker(Document):
	"""One saved keyword search for an Objective (like CV Match Making): Draft -> Locked -> Closed.

	While Locked, the parties it picked are not offered to other Campaign Makers of the same Objective.
	"""

	def onload(self):
		# The result rows are never sent with the form (thousands of rows made it slow and sometimes cut the
		# response off). The form asks for them one page at a time: see get_results().
		self.set_onload("result_counts", result_counts(self.name))
		self.set("results", [])

	def update_child_table(self, fieldname, df=None):
		# The form does not carry the result rows, so a normal Save must leave them alone.
		# Only Run (which builds the whole list) may replace them.
		if fieldname == "results" and not self.flags.save_results:
			return
		super().update_child_table(fieldname, df)

	def on_update(self):
		from spl_crm.spl_crm.doctype.objective.objective import sync_matching

		before = self.get_doc_before_save()
		sync_matching(self, before.objective_id if before else None)

	def on_trash(self):
		from spl_crm.spl_crm.doctype.objective.objective import remove_matching

		remove_matching(self.objective_id, self.name)

	def module_mask(self):
		return sum(bit for field, bit in MODULE_CHECKS if self.get(field))

	def module_names(self):
		return ", ".join(S.MODULE_LABELS[bit] for field, bit in MODULE_CHECKS if self.get(field))

	def validate(self):
		before = None if self.is_new() else self.get_doc_before_save()
		if self.is_new() or not self.status:
			self.status = rules.DRAFT  # records saved before the status field existed are Draft
		if before:
			was = before.status or rules.DRAFT
			if self.status != was and not self.flags.status_change_ok:
				frappe.throw(_("Use the status buttons to change the status."))
			if was != rules.DRAFT and not self.flags.status_change_ok:
				self._check_frozen(before)
		try:
			brackets.parse_search(self.and_keywords, self.or_keywords)
		except tk.KeywordError as e:
			frappe.throw(_(str(e)))
		if not (self.check_lead or self.check_customer or self.check_enquiry):
			frappe.throw(_("Tick at least one of Enquiry, Lead or Customer: they decide who can be picked."))
		if not self.max_results or not (1 <= int(self.max_results) <= MAX_ROWS):
			frappe.throw(_("Maximum Rows to Keep must be between 1 and {0}.").format(MAX_ROWS))

	def _check_frozen(self, before):
		for f in FROZEN:
			if (self.get(f) or 0) != (before.get(f) or 0) and (self.get(f) or "") != (before.get(f) or ""):
				frappe.throw(_("{0} cannot be changed while the Campaign Maker is {1}.").format(self.meta.get_label(f), before.status))

	def locked_parties(self):
		"""(party_type, party) already picked by another Locked Campaign Maker of the same Objective."""
		if not self.objective_id:
			return set()
		rows = frappe.db.sql(
			"""select r.party_type, r.party from `tabCampaign Maker Result` r
			join `tabCampaign Maker` c on c.name = r.parent
			where c.objective_id = %s and c.status = 'Locked' and c.name != %s and r.picked = 1""",
			(self.objective_id, self.name or ""),
		)
		return {(t, p) for t, p in rows}

	@frappe.whitelist()
	def run(self):
		"""Search now: fill Results, the summary and one History row. Draft only. Saves the document."""
		from spl_crm.campaign_matching import query

		self.check_permission("write")
		if (self.status or rules.DRAFT) != rules.DRAFT:
			frappe.throw(_("Run is only possible in Draft. Ask a System Manager to move it back to Draft."))
		self.validate()
		exclude = self.locked_parties() if self.skip_picked else set()
		try:
			res = query.search(
				self.and_keywords, self.or_keywords, self.module_mask(), max_results=int(self.max_results), exclude=exclude,
				relation=self.box_relation or query.OPTIONAL,
			)
		except tk.KeywordError as e:
			frappe.throw(_(str(e)))

		details = contacts.lookup([(r["party_type"], r["party"]) for r in res["rows"]])
		no_contact = 0
		for key, vals in list(details.items()):
			details[key], missing = contacts.for_channel(vals, self.campaign_type)
			no_contact += 1 if missing else 0
		self.set("results", [])
		for r in res["rows"]:
			r["snippet"] = (r["snippet"] or "")[:400]
			r["matched_in"] = (r["matched_in"] or "")[:300]
			row = {k: r[k] for k in (
				"party_type", "party", "party_name", "matched_in", "snippet", "words_found",
				"words_missing", "matched_count", "total_count", "match_percent",
			)}
			row["picked"] = 1
			row.update(details.get((r["party_type"], r["party"]), {}))
			self.append("results", row)
		self.last_run_on = now_datetime()
		self.total_matches = res["total"]
		self.skipped_count = res["skipped"]
		self.not_count = res["not_removed"]
		self.no_contact_count = no_contact
		self.seconds = res["seconds"]
		self.module_summary = " | ".join(f"{k}: {v}" for k, v in sorted(res["facets"].items(), key=lambda kv: -kv[1]))
		self.flags.ignore_links = True  # every party in the list was just read from the database
		self.flags.save_results = True  # Run replaces the whole list
		self.append("history", {
			"run_on": self.last_run_on,
			"run_by": frappe.session.user,
			"and_keywords": self.and_keywords,
			"or_keywords": self.or_keywords,
			"modules": self.module_names(),
			"total_matches": res["total"],
			"skipped": res["skipped"],
			"seconds": res["seconds"],
		})
		self.save()
		return {
			"total": res["total"],
			"shown": len(res["rows"]),
			"skipped": res["skipped"],
			"left_out": res["left_out"],
			"not_removed": res["not_removed"],
			"no_contact": no_contact,
			"seconds": res["seconds"],
			"facets": res["facets"],
		}

	@frappe.whitelist()
	def change_status(self, status):
		"""Draft -> Locked (locks the picked parties), Locked -> Closed (releases them). Other moves: System Manager only."""
		self.check_permission("write")
		old = self.status or rules.DRAFT
		ok, why = rules.can_change(old, status, _is_manager())
		if not ok:
			frappe.throw(_(why), frappe.PermissionError)
		if old == status:
			return {"status": status}
		dropped = 0
		if status == rules.OPEN:
			counts = result_counts(self.name)
			if not counts["total"]:
				frappe.throw(_("Run the search first: there is nobody to pick yet."))
			if self.skip_picked:
				dropped = self._unpick_locked()
			if not result_counts(self.name)["picked"]:
				frappe.throw(_("Nobody is picked. Tick at least one party before locking."))
			self.opened_on, self.opened_by = now_datetime(), frappe.session.user
			self.closed_on = self.closed_by = None
		elif status == rules.CLOSED:
			self.closed_on, self.closed_by = now_datetime(), frappe.session.user
		self.status = status
		self.flags.status_change_ok = True
		self.flags.ignore_links = True
		self.save()
		return {"status": status, "dropped": dropped, "picked": result_counts(self.name)["picked"]}

	def _unpick_locked(self):
		"""Untick the picked parties that another Locked Campaign Maker of this Objective already holds."""
		locked = self.locked_parties()
		if not locked:
			return 0
		rows = frappe.db.sql(
			"select name, party_type, party from `tabCampaign Maker Result` where parent = %s and parenttype = 'Campaign Maker' and parentfield = 'results' and picked = 1",
			(self.name,),
		)
		names = [n for n, t, p in rows if (t, p) in locked]
		for i in range(0, len(names), 500):
			part = names[i : i + 500]
			frappe.db.sql(
				"update `tabCampaign Maker Result` set picked = 0 where name in ({0})".format(", ".join(["%s"] * len(part))),
				tuple(part),
			)
		return len(names)


# ---- paged results: the form reads and ticks the list one page at a time -----------------------------------------

SEARCH_COLUMNS = ("party_name", "party", "party_type", "mobile_no", "whatsapp_no", "email", "words_found", "matched_in")
FILTERS = ("All", "Picked", "Not picked")


def _like(text):
	return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _where(name, search, flt):
	where = ["parent = %s", "parenttype = 'Campaign Maker'", "parentfield = 'results'"]
	params = [name]
	search = (search or "").strip()[:100]
	if search:
		where.append("(" + " or ".join(f"`{c}` like %s" for c in SEARCH_COLUMNS) + ")")
		params += [_like(search)] * len(SEARCH_COLUMNS)
	if flt == "Picked":
		where.append("picked = 1")
	elif flt == "Not picked":
		where.append("picked = 0")
	return " and ".join(where), params


def _int(value, default, low, high):
	try:
		return max(low, min(high, int(value)))
	except (TypeError, ValueError):
		return default


@frappe.whitelist()
def get_results(name, page=1, page_size=50, search="", picked="All"):
	"""One page of the result list: rows (in rank order), the filtered total and the overall counts."""
	frappe.has_permission("Campaign Maker", "read", name, throw=True)
	flt = picked if picked in FILTERS else "All"
	size = _int(page_size, 50, 1, max(PAGE_SIZES))
	where, params = _where(name, search, flt)
	matching = int(frappe.db.sql(f"select count(*) from `tabCampaign Maker Result` where {where}", params)[0][0])
	pages = max(1, -(-matching // size))
	page = _int(page, 1, 1, pages)
	rows = frappe.db.sql(
		f"""select name, party_type, party, party_name, mobile_no, whatsapp_no, email, match_percent, matched_count,
		total_count, words_found, words_missing, matched_in, snippet, picked
		from `tabCampaign Maker Result` where {where} order by idx limit %s offset %s""",
		params + [size, (page - 1) * size],
		as_dict=True,
	)
	return {"rows": rows, "matching": matching, "page": page, "pages": pages, "page_size": size, **result_counts(name)}


def _editable(name):
	frappe.has_permission("Campaign Maker", "write", name, throw=True)
	if (frappe.db.get_value("Campaign Maker", name, "status") or rules.DRAFT) != rules.DRAFT:
		frappe.throw(_("The picked list cannot be changed once the Campaign Maker is locked. Ask a System Manager to move it back to Draft."))


def _sync_objective_count(name):
	"""Keep the picked count shown on the Objective in step with the list."""
	frappe.db.sql(
		"update `tabObjective Campaign Maker` set picked_count = %s where campaign_maker = %s",
		(result_counts(name)["picked"], name),
	)


@frappe.whitelist(methods=["POST"])
def set_picked(name, row, picked):
	"""Tick or untick one party."""
	_editable(name)
	picked = 1 if int(picked) else 0
	frappe.db.sql(
		"update `tabCampaign Maker Result` set picked = %s where name = %s and parent = %s and parenttype = 'Campaign Maker' and parentfield = 'results'",
		(picked, row, name),
	)
	_sync_objective_count(name)
	return result_counts(name)


@frappe.whitelist(methods=["POST"])
def set_picked_all(name, picked, search="", filter="All"):
	"""Tick or untick every party the search box and filter currently show (all pages)."""
	_editable(name)
	picked = 1 if int(picked) else 0
	where, params = _where(name, search, filter if filter in FILTERS else "All")
	frappe.db.sql(f"update `tabCampaign Maker Result` set picked = %s where {where}", [picked] + params)
	_sync_objective_count(name)
	return result_counts(name)
