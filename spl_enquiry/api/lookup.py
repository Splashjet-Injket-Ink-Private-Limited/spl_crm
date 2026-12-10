"""Existing-party lookup for the Enquiry banner. Read-only; logged-in users with Enquiry read access.

Drop-in replacement for the Server Script "Enquiry - Existing Party Lookup" (API method
enquiry_existing_party): same arguments, same JSON shape. Switching the banner over is Step 10.
"""

import frappe

from spl_enquiry import matching
from spl_enquiry.utils.settings import repeat_window_days


@frappe.whitelist(methods=["GET", "POST"])
def existing_party(name=None, phone=None, whatsapp_no=None, alt_phone=None, email=None, alt_email=None):
	if frappe.session.user == "Guest":
		frappe.throw("Login required", frappe.PermissionError)
	frappe.has_permission("Enquiry", "read", throw=True)

	result = matching.find_existing(
		phones=[phone, whatsapp_no, alt_phone],
		emails=[email, alt_email],
		exclude_enquiry=name or None,
		repeat_window_days=repeat_window_days(),
	)
	return matching.public_shape(result)
