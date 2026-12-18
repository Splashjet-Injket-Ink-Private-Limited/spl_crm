"""Whitelisted helpers for Campaign Maker (the doctype's Run button uses the document method; these serve other callers)."""

import frappe

from spl_crm.campaign_matching import query
from spl_crm.campaign_matching import tokenizer as tk
from spl_crm.spl_crm.doctype.campaign_maker.campaign_maker import MODULE_CHECKS


@frappe.whitelist()
def search(and_keywords=None, or_keywords=None, modules=None, max_results=100, relation=None):
	"""One-off search without saving. `modules` is a list of field names (check_lead, also_address, ...); default all."""
	frappe.has_permission("Campaign Maker", "read", throw=True)
	chosen = frappe.parse_json(modules) if modules else [f for f, _ in MODULE_CHECKS]
	mask = sum(bit for f, bit in MODULE_CHECKS if f in chosen)
	if not mask:
		frappe.throw("Choose at least one module.")
	try:
		return query.search(and_keywords, or_keywords, mask, max_results=min(int(max_results), 1000), relation=relation or query.OPTIONAL)
	except tk.KeywordError as e:
		frappe.throw(str(e))
