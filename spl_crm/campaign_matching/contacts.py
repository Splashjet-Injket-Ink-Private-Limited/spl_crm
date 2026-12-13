"""The e-mail, mobile and WhatsApp number to show for a picked party.

Where each comes from (first non-empty wins, in this order):
  Lead      : the Lead's own fields, then its linked Contacts, then Enquiries of that lead
  Customer  : the Customer's own fields, then its primary Contact, then other linked Contacts, then the Lead it came from
              (Customer.lead_name) and that lead's Contacts, then Enquiries matched to it
  Enquiry   : the Enquiry's own fields
WhatsApp is only a number somebody entered as WhatsApp (Lead / Enquiry whatsapp_no); it is never guessed from the mobile.

The picking rules are pure (tested offline); lookup() reads the database in a few batched queries.
"""

import re

LIMIT = 800  # ids per IN (...) list


def clean_email(v):
	v = (v or "").strip().lower()
	return v if "@" in v and " " not in v else None


def clean_phone(v):
	v = " ".join(str(v or "").split())
	return v if re.search(r"\d{5,}", v) else None


def first(values, cleaner):
	for v in values:
		c = cleaner(v)
		if c:
			return c
	return ""


def pick(emails, mobiles, whatsapps):
	"""Each argument is a list of raw values in priority order. Returns the three chosen values."""
	return {
		"email": first(emails, clean_email),
		"mobile_no": first(mobiles, clean_phone),
		"whatsapp_no": first(whatsapps, clean_phone),
	}


WHATSAPP, EMAIL = "WhatsApp", "Email"


def for_channel(values, channel):
	"""Keep only what the campaign type needs. WhatsApp: WhatsApp + mobile number, no email. Email: the email only.

	Returns (kept values, True when the party has nothing usable for this channel)."""
	if channel == EMAIL:
		out = {"email": values.get("email", ""), "mobile_no": "", "whatsapp_no": ""}
		return out, not out["email"]
	out = {"email": "", "mobile_no": values.get("mobile_no", ""), "whatsapp_no": values.get("whatsapp_no", "")}
	return out, not (out["mobile_no"] or out["whatsapp_no"])


def _chunks(seq, n=LIMIT):
	seq = list(seq)
	for i in range(0, len(seq), n):
		yield seq[i : i + n]


def lookup(parties):
	"""{(party_type, party): {"email", "mobile_no", "whatsapp_no"}} for the given final parties."""
	import frappe

	def rows(sql, names, extra=()):
		out = []
		for part in _chunks(names):
			out += frappe.db.sql(sql.replace("%IN%", ",".join(["%s"] * len(part))), list(extra) + part, as_dict=True)
		return out

	parties = list(dict.fromkeys(parties))
	customers = [p for t, p in parties if t == "Customer"]
	lead_names = {p for t, p in parties if t == "Lead"}
	enquiries = [p for t, p in parties if t == "Enquiry"]

	cust = {r["name"]: r for r in rows(
		"select name, email_id, mobile_no, custom_mobile_phone, custom_primary_phone, lead_name, customer_primary_contact "
		"from `tabCustomer` where name in (%IN%)", customers)}
	for r in cust.values():
		if r.get("lead_name"):
			lead_names.add(r["lead_name"])
	leads = {r["name"]: r for r in rows(
		"select name, email_id, mobile_no, whatsapp_no, phone from `tabLead` where name in (%IN%)", sorted(lead_names))}

	# contacts linked to the customers and leads
	link_names = customers + sorted(lead_names)
	contacts, by_owner = {}, {}
	for r in rows(
		"select dl.link_doctype, dl.link_name, c.name, c.email_id, c.mobile_no, c.phone, c.modified "
		"from `tabDynamic Link` dl join `tabContact` c on c.name = dl.parent "
		"where dl.parenttype='Contact' and dl.link_doctype in ('Customer','Lead') and dl.link_name in (%IN%)", link_names):
		contacts[r["name"]] = r
		by_owner.setdefault((r["link_doctype"], r["link_name"]), []).append(r["name"])
	cemail, cphone = {}, {}
	if contacts:
		for r in rows("select parent, email_id, is_primary from `tabContact Email` where parent in (%IN%) order by is_primary desc, idx", list(contacts)):
			cemail.setdefault(r["parent"], []).append(r["email_id"])
		for r in rows("select parent, phone, is_primary_mobile_no, is_primary_phone from `tabContact Phone` where parent in (%IN%) order by is_primary_mobile_no desc, is_primary_phone desc, idx", list(contacts)):
			cphone.setdefault(r["parent"], []).append(r["phone"])

	def contact_values(owner, primary=None):
		names = by_owner.get(owner, [])
		names.sort(key=lambda n: (n != primary, str(contacts[n]["modified"])), reverse=False)
		em, mo = [], []
		for n in names:
			c = contacts[n]
			em += [c.get("email_id")] + cemail.get(n, [])
			mo += [c.get("mobile_no")] + cphone.get(n, []) + [c.get("phone")]
		return em, mo

	enq_by = {"Lead": {}, "Customer": {}}
	enq_rows = []
	if lead_names or customers:
		enq_rows += rows("select name, lead, matched_customer, email, alt_email, phone, alt_phone, whatsapp_no from `tabEnquiry` where lead in (%IN%)", sorted(lead_names))
		enq_rows += rows("select name, lead, matched_customer, email, alt_email, phone, alt_phone, whatsapp_no from `tabEnquiry` where matched_customer in (%IN%)", customers)
	for r in enq_rows:
		if r.get("lead"):
			enq_by["Lead"].setdefault(r["lead"], []).append(r)
		if r.get("matched_customer"):
			enq_by["Customer"].setdefault(r["matched_customer"], []).append(r)
	own_enq = {r["name"]: r for r in rows(
		"select name, email, alt_email, phone, alt_phone, whatsapp_no from `tabEnquiry` where name in (%IN%)", enquiries)}

	def enq_values(items):
		em, mo, wa = [], [], []
		for e in items:
			em += [e.get("email"), e.get("alt_email")]
			mo += [e.get("phone"), e.get("alt_phone")]
			wa.append(e.get("whatsapp_no"))
		return em, mo, wa

	out = {}
	for t, p in parties:
		em, mo, wa = [], [], []
		if t == "Lead":
			l = leads.get(p, {})
			em, mo, wa = [l.get("email_id")], [l.get("mobile_no"), l.get("phone")], [l.get("whatsapp_no")]
			ce, cm = contact_values(("Lead", p))
			em, mo = em + ce, mo + cm
			ee, emo, ewa = enq_values(enq_by["Lead"].get(p, []))
			em, mo, wa = em + ee, mo + emo, wa + ewa
		elif t == "Customer":
			c = cust.get(p, {})
			em = [c.get("email_id")]
			mo = [c.get("mobile_no"), c.get("custom_mobile_phone"), c.get("custom_primary_phone")]
			ce, cm = contact_values(("Customer", p), c.get("customer_primary_contact"))
			em, mo = em + ce, mo + cm
			lead = leads.get(c.get("lead_name"), {})
			if lead:
				em.append(lead.get("email_id"))
				mo += [lead.get("mobile_no"), lead.get("phone")]
				wa.append(lead.get("whatsapp_no"))
				le, lm = contact_values(("Lead", c["lead_name"]))
				em, mo = em + le, mo + lm
			ee, emo, ewa = enq_values(enq_by["Customer"].get(p, []))
			em, mo, wa = em + ee, mo + emo, wa + ewa
		elif t == "Enquiry":
			em, mo, wa = enq_values([own_enq.get(p, {})])
		out[(t, p)] = pick(em, mo, wa)
	return out
