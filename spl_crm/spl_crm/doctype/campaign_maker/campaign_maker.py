# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from spl_crm.campaign_matching import contacts, rules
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
FROZEN = ("objective_id", "campaign_type", "and_keywords", "or_keywords", "max_results", "skip_picked") + tuple(f for f, _b in MODULE_CHECKS)


def _is_manager():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


class CampaignMaker(Document):
	"""One saved keyword search for an Objective (like CV Match Making): Draft -> Locked -> Closed.

	While Locked, the parties it picked are not offered to other Campaign Makers of the same Objective.
	"""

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
			tk.parse_query(self.and_keywords, self.or_keywords)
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
		now = [(r.party_type, r.party, int(r.picked or 0)) for r in self.results]
		was = [(r.party_type, r.party, int(r.picked or 0)) for r in before.results]
		if now != was:
			frappe.throw(_("The picked list cannot be changed while the Campaign Maker is {0}.").format(before.status))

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
				self.and_keywords, self.or_keywords, self.module_mask(), max_results=int(self.max_results), exclude=exclude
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
			if not self.results:
				frappe.throw(_("Run the search first: there is nobody to pick yet."))
			if self.skip_picked:
				locked = self.locked_parties()
				for r in self.results:
					if r.picked and (r.party_type, r.party) in locked:
						r.picked = 0
						dropped += 1
			if not any(int(r.picked or 0) for r in self.results):
				frappe.throw(_("Nobody is picked. Tick at least one party before opening."))
			self.opened_on, self.opened_by = now_datetime(), frappe.session.user
			self.closed_on = self.closed_by = None
		elif status == rules.CLOSED:
			self.closed_on, self.closed_by = now_datetime(), frappe.session.user
		self.status = status
		self.flags.status_change_ok = True
		self.flags.ignore_links = True
		self.save()
		return {"status": status, "dropped": dropped, "picked": sum(int(r.picked or 0) for r in self.results)}
