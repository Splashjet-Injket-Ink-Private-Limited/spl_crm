"""Read access to Enquiry Integration Settings. Every caller goes through here."""

import frappe

DOCTYPE = "Enquiry Integration Settings"

SOURCE_SWITCHES = {
	"website": "enable_website",
	"indiamart": "enable_indiamart",
	"meta": "enable_meta",
	"google_ads": "enable_google_ads",
}


def get_settings():
	return frappe.get_cached_doc(DOCTYPE)


def is_enabled(source):
	"""True only when the source's switch is ticked. Unknown sources are always off."""
	field = SOURCE_SWITCHES.get(source)
	if not field:
		return False
	return bool(frappe.db.get_single_value(DOCTYPE, field))


def get_secret(fieldname):
	"""The decrypted value of a Password field, or None. Never log the result."""
	return get_settings().get_password(fieldname, raise_exception=False) or None


def repeat_window_days():
	days = frappe.db.get_single_value(DOCTYPE, "repeat_window_days")
	return 30 if days is None else int(days)


def test_mode():
	return bool(frappe.db.get_single_value(DOCTYPE, "test_mode"))
