"""SPL Email Settings with every default filled in.

Read straight from tabSingles so "never saved" (use the safe default) differs from "saved as 0": test mode and approval
are ON until someone switches them off."""

import frappe
from frappe.utils import cint

from spl_crm.email_campaign import SETTINGS, rules

DEFAULTS = {
	"test_mode": 1,
	"require_approval": 1,
	"require_test": 0,
	"hours_start": rules.DEFAULT_START_HOUR,
	"hours_end": rules.DEFAULT_END_HOUR,
}


def _stored():
	return dict(frappe.db.sql("select field, value from `tabSingles` where doctype = %s", (SETTINGS,)))


def get_settings():
	v = _stored()

	def num(field, fallback):
		return cint(v[field]) if v.get(field) not in (None, "") else fallback

	allowed, _bad = rules.parse_addresses(v.get("test_allowed_emails") or "")
	return frappe._dict(
		test_mode=num("test_mode", DEFAULTS["test_mode"]),
		test_allowed=set(allowed),
		require_approval=num("require_approval", DEFAULTS["require_approval"]),
		require_test=num("require_test", DEFAULTS["require_test"]),
		default_email_account=v.get("default_email_account") or None,
		default_speed=num("default_speed", 0) or rules.DEFAULT_SPEED,
		default_daily_limit=num("default_daily_limit", 0) or rules.DEFAULT_DAILY_LIMIT,
		failure_streak=num("failure_streak", 0) or rules.DEFAULT_FAILURE_STREAK,
		# start == end means any time of day
		hours_start=num("hours_start", DEFAULTS["hours_start"]) % 24,
		hours_end=num("hours_end", DEFAULTS["hours_end"]) % 24,
		footer=v.get("footer") or "",
	)
