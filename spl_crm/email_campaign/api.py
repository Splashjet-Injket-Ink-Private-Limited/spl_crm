"""Whitelisted calls for the Campaign Maker form and the Email Recipient Set form."""

import frappe

from spl_crm.email_campaign import CAMPAIGN, SET, audience


@frappe.whitelist()
def review_set(campaign_maker):
	"""Who would be in a Set from this Locked Email Campaign Maker and who would be left out, with the reason."""
	return audience.review_set(campaign_maker)


@frappe.whitelist(methods=["POST"])
def create_set(campaign_maker, title, keep=None):
	"""Lock a Set from the people left ticked in the review window; returns {"name"}."""
	return {"name": audience.create_set(campaign_maker, title, frappe.parse_json(keep) if isinstance(keep, str) else keep)}


@frappe.whitelist(methods=["POST"])
def create_campaign_from_set(recipient_set, title=None):
	name, t = audience.create_from_set(recipient_set, title)
	return {"name": name, "totals": t}


@frappe.whitelist()
def set_people(recipient_set, limit=500):
	"""The people of a locked Set, for its form."""
	if not frappe.has_permission(SET, "read", recipient_set):
		frappe.throw(frappe._("You cannot read Set {0}.").format(recipient_set), frappe.PermissionError)
	return audience.set_members(recipient_set)[: int(limit)]


@frappe.whitelist()
def campaigns_for(campaign_maker):
	"""The Sets and email campaigns already made from this Campaign Maker (newest first)."""
	if not frappe.has_permission("Campaign Maker", "read", campaign_maker):
		return {"sets": [], "campaigns": []}
	sets = []
	if frappe.db.exists("DocType", SET):  # not there until `bench migrate` has run
		sets = frappe.get_list(SET, filters={"campaign_maker": campaign_maker}, fields=["name", "title", "included_count"], order_by="creation desc", limit_page_length=20)
	return {
		"sets": sets,
		"campaigns": frappe.get_list(
			CAMPAIGN,
			filters={"campaign_maker": campaign_maker},
			fields=["name", "title", "status", "c_total", "c_sent"],
			order_by="creation desc",
			limit_page_length=20,
		),
	}
