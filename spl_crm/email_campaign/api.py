"""Whitelisted calls for the Campaign Maker form."""

import frappe

from spl_crm.email_campaign import CAMPAIGN, audience


@frappe.whitelist(methods=["POST"])
def create_from_campaign_maker(campaign_maker, title=None):
	name, t = audience.create_from_campaign_maker(campaign_maker, title)
	return {"name": name, "totals": t}


@frappe.whitelist()
def campaigns_for(campaign_maker):
	"""The email campaigns already made from this Campaign Maker (newest first)."""
	if not frappe.has_permission("Campaign Maker", "read", campaign_maker):
		return []
	return frappe.get_list(
		CAMPAIGN,
		filters={"campaign_maker": campaign_maker},
		fields=["name", "title", "status", "c_total", "c_sent"],
		order_by="creation desc",
		limit_page_length=20,
	)
