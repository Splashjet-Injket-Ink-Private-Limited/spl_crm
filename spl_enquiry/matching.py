"""Who is this enquiry from? Read-only: finds existing Customers, Leads, Contacts and earlier Enquiries.

Phones are normalised with splinh's normalize_phone_key and looked up in splinh's Phone Lookup
index (find_all_by_key); both are imported, never edited. Emails are matched against Contact
Email and Lead.email_id, the same as the Server Script "Enquiry - Existing Party Lookup".

find_existing() returns the exact JSON shape the Enquiry banner already uses:
    {customers: [{name, label}], leads: [{name, label, status}], contacts: [{name, label}],
     matched_by: ["Phone", "Email"], previous_enquiries: int, last_enquiry: {name, enquiry_date, source} | None}
plus one private key, "_recent_previous", that tag() uses and the API strips.

Nothing in this module writes to the database.
"""

import frappe
from frappe.utils import add_days, now_datetime

MAX_LISTED = 5
MAX_HOLDERS_PER_NUMBER = 20
MAX_PREVIOUS = 50

PHONE_FIELDS = ("phone", "whatsapp_no", "alt_phone")
EMAIL_FIELDS = ("email", "alt_email")

# match_status values, in precedence order (first wins). Must match the Enquiry Select options.
EXISTING_CUSTOMER = "Existing Customer"
EXISTING_LEAD = "Existing Lead"
EXISTING_CONTACT = "Existing Contact"
REPEAT = "Repeat Enquiry"
NEW = "New"


# ---------------------------------------------------------------- pure helpers (tested offline)


def phone_key(raw, normalize, country_code="91", national_length=10):
	"""splinh's "+<digits>" key, or None. `normalize` is splinh.custom.phone_normalize.normalize_phone_key."""
	if not raw:
		return None
	return normalize(str(raw), default_country_code=country_code, default_national_length=national_length)


def phone_variants(raw, key, country_code="91", national_length=10):
	"""Spellings an earlier Enquiry may hold for the same number: as typed, the key, and the bare national number."""
	out = []
	for v in (str(raw).strip() if raw else None, key):
		if v and v not in out:
			out.append(v)
	prefix = "+" + country_code
	if key and key.startswith(prefix) and len(key) == len(prefix) + national_length:
		national = key[len(prefix):]
		for v in (national, "0" + national, country_code + national):
			if v not in out:
				out.append(v)
	return out


def clean_emails(values):
	out = []
	for e in values:
		e = str(e).strip().lower() if e else ""
		if "@" in e and e not in out:
			out.append(e)
	return out


def decide_status(result):
	"""match_status from a find_existing() result. Customer > Lead > Contact > Repeat (within window) > New."""
	if result.get("customers"):
		return EXISTING_CUSTOMER
	if result.get("leads"):
		return EXISTING_LEAD
	if result.get("contacts"):
		return EXISTING_CONTACT
	if result.get("_recent_previous"):
		return REPEAT
	return NEW


def tag_values(result):
	"""Field values to set on an Enquiry from a find_existing() result. Never creates anything."""
	status = decide_status(result)
	first = lambda key: (result.get(key) or [{}])[0].get("name")  # noqa: E731
	matched_by = (result.get("matched_by") or [None])[0]
	return {
		"match_status": status,
		"matched_customer": first("customers"),
		"lead": first("leads"),
		"matched_contact": first("contacts"),
		"matched_by": matched_by if status != NEW else None,
	}


# ---------------------------------------------------------------- database lookups (read-only)


def _conf():
	return (
		str(frappe.conf.get("splinh_default_country_code") or "91"),
		int(frappe.conf.get("splinh_default_national_length") or 10),
	)


def find_existing(phones=(), emails=(), exclude_enquiry=None, repeat_window_days=30):
	"""Every existing party holding one of these phones or emails, and earlier Enquiries from them."""
	from splinh.custom.phone_lookup import find_all_by_key
	from splinh.custom.phone_normalize import normalize_phone_key

	country_code, national_length = _conf()
	raw_phones = [p for p in phones if p]
	keys, variants = [], []
	for p in raw_phones:
		k = phone_key(p, normalize_phone_key, country_code, national_length)
		if k and k not in keys:
			keys.append(k)
		for v in phone_variants(p, k, country_code, national_length):
			if v not in variants:
				variants.append(v)
	email_list = clean_emails(emails)

	customers, leads, contacts, matched_by = {}, {}, {}, []

	def note(how):
		if how not in matched_by:
			matched_by.append(how)

	def add_contact(name, how):
		if name in contacts:
			return
		contacts[name] = frappe.db.get_value("Contact", name, "full_name") or name
		customer = frappe.db.get_value(
			"Dynamic Link",
			{"parenttype": "Contact", "parent": name, "link_doctype": "Customer"},
			"link_name",
		)
		if customer and customer not in customers and frappe.db.exists("Customer", customer):
			customers[customer] = frappe.db.get_value("Customer", customer, "customer_name") or customer
		note(how)

	def add_lead(name, how):
		if name in leads:
			return
		v = frappe.db.get_value("Lead", name, ["lead_name", "company_name", "status"], as_dict=True)
		if not v:
			return
		leads[name] = {"label": v.company_name or v.lead_name or name, "status": v.status}
		# a Lead that was converted: its Customer points back through Customer.lead_name
		customer = frappe.db.get_value("Customer", {"lead_name": name}, ["name", "customer_name"], as_dict=True)
		if customer and customer.name not in customers:
			customers[customer.name] = customer.customer_name or customer.name
		note(how)

	for key in keys:
		for row in find_all_by_key(key, limit=MAX_HOLDERS_PER_NUMBER):
			if row["doctype"] == "Contact":
				add_contact(row["name"], "Phone")
			elif row["doctype"] == "Lead":
				add_lead(row["name"], "Phone")

	for e in email_list:
		for c in frappe.get_all("Contact Email", filters={"email_id": e, "parenttype": "Contact"}, pluck="parent", limit=5):
			add_contact(c, "Email")
		for lead in frappe.get_all("Lead", filters={"email_id": e}, pluck="name", limit=5):
			add_lead(lead, "Email")

	previous = _previous_enquiries(variants, email_list, exclude_enquiry)
	since = add_days(now_datetime(), -int(repeat_window_days or 0))
	recent = [p for p in previous if p.get("_at") and p["_at"] >= since] if repeat_window_days else []

	last = previous[0] if previous else None
	return {
		"customers": [{"name": k, "label": v} for k, v in customers.items()][:MAX_LISTED],
		"leads": [{"name": k, "label": v["label"], "status": v["status"]} for k, v in leads.items()][:MAX_LISTED],
		"contacts": [{"name": k, "label": v} for k, v in contacts.items()][:MAX_LISTED],
		"matched_by": matched_by,
		"previous_enquiries": len(previous),
		"last_enquiry": {k: last[k] for k in ("name", "enquiry_date", "source")} if last else None,
		"_recent_previous": len(recent),
	}


def _previous_enquiries(variants, emails, exclude):
	"""Earlier Enquiries holding any spelling of these phones or these emails, newest first."""
	found = {}
	fields = ["name", "enquiry_date", "source", "enquiry_datetime", "creation"]
	not_self = ["!=", exclude or ""]
	lookups = [(f, variants) for f in PHONE_FIELDS if variants] + [(f, emails) for f in EMAIL_FIELDS if emails]
	for field, values in lookups:
		for r in frappe.get_all(
			"Enquiry",
			filters={field: ["in", values], "name": not_self},
			fields=fields,
			order_by="creation desc",
			limit=MAX_PREVIOUS,
		):
			if r.name not in found:
				found[r.name] = {
					"name": r.name,
					"enquiry_date": r.enquiry_date,
					"source": r.source,
					"_at": r.enquiry_datetime or r.creation,
				}
	return sorted(found.values(), key=lambda x: str(x["enquiry_date"] or ""), reverse=True)


def public_shape(result):
	"""The banner's JSON: drops private keys."""
	return {k: v for k, v in result.items() if not k.startswith("_")}
