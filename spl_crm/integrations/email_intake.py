"""Enquiry emails on info@ -> Enquiry, using the same create_enquiry() service as every other channel.

Two senders are read:
  website    Elementor form mail from email@ / mail@splashjet-ink.com  ("Label: value" text)
  indiamart  IndiaMART buyer mail from <name>-<query id>-<n>-<n>@reply.indiamart.com (HTML)
Everything else on the mailbox (expo promotions, DILO, IndiaMART promotions sent from
indiamart.com) is ignored.

Flow: Communication after_insert (hook, cheap, never raises) -> background job process() ->
parse -> create_enquiry(). The Enquiry gets the same default owner as every other channel.

Switches (Enquiry Integration Settings, their own, independent of the push/webhook switches):
  "Convert info@ Emails to Enquiries"   on/off for both website and IndiaMART mail
  "Email Conversion: Log Only (Test)"   process() logs what it WOULD create (Integration Request,
                                        Completed) and creates nothing

A mail that cannot be fully read still becomes an Enquiry with whatever was found, the raw text is
kept, and sync_error says what is missing. An unreadable mail is never dropped silently.

Re-delivery of the same mail never makes a second Enquiry: the reference id is the IndiaMART query
id from the sender address, or a hash of the form values and their date and time for the website.
"""

import hashlib
import html
import re
from datetime import datetime
from email.utils import parseaddr

import frappe
from frappe.utils import get_datetime

from spl_crm.utils import integration_log
from spl_crm.utils.settings import DOCTYPE as SETTINGS

EMAIL_ACCOUNT = "Info-Splashjet"
WEBSITE_SENDERS = frozenset({"email@splashjet-ink.com", "mail@splashjet-ink.com"})
# Website forms whose mail comes FROM THE VISITOR'S OWN ADDRESS (reply-to style), so the sender cannot be trusted
# or listed; they are recognised by their subject. Replies and forwards ("Re:", "Fwd:") are never enquiries.
FORM_SUBJECT = re.compile(r"^\s*(website|contact form|landing page) enquiry\b", re.I)
NOT_AN_ORIGINAL = re.compile(r"^\s*(re|fw|fwd)\s*:", re.I)
INDIAMART_DOMAIN = "reply.indiamart.com"
INDIAMART_CALL_SENDER = "call-support@indiamart.com"  # "You missed a business call" alerts
LOG_SOURCE = "Email"
MAX_MESSAGE = 10000
MAX_TEXT = 2000

WEBSITE_FORM_LABELS = (
	"Name",
	"Business Email",
	"Phone Number",
	"City",
	"Country",
	"Product Of Interest",
	"Description",
	"Data Consent To Respond & Market",
	"Data Consent To Response",
	"Data Consent To Market",
)
WEBSITE_META_LABELS = ("Date", "Time", "Page URL", "User Agent", "Remote IP", "Powered by")
NOT_GIVEN = ("", "not provided", "not available", "n/a", "na", "-")


# ---------------------------------------------------------------- pure helpers (tested offline)


def sender_address(sender):
	return (parseaddr(sender or "")[1] or "").strip().lower()


def is_form_subject(subject):
	return bool(FORM_SUBJECT.match(re.sub(r"\s+", " ", subject or "")))


def classify(sender, subject=None):
	"""'website', 'indiamart' or None. Who sent it, plus the subject for forms that mail from the visitor's address."""
	addr = sender_address(sender)
	# IndiaMART itself puts "Re:" on its "You have a new message from <buyer>" mails, so that prefix does not
	# disqualify them. For everything else a Re:/Fwd: is a reply or a forward, never the original enquiry.
	if NOT_AN_ORIGINAL.match(subject or "") and not addr.endswith("@" + INDIAMART_DOMAIN):
		return None
	if addr in WEBSITE_SENDERS:
		return "website"
	if is_form_subject(subject):
		return "website"
	if addr == INDIAMART_CALL_SENDER:
		return "indiamart"
	local, _, domain = addr.partition("@")
	if domain == INDIAMART_DOMAIN and re.search(r"-\d{6,}-\d+-\d+$", local):
		return "indiamart"
	return None


def html_to_text(content):
	"""Readable lines from a mail's HTML. A label/colon/value split over three lines is rejoined."""
	if not content:
		return ""
	t = re.sub(r"(?is)<(style|script)\b.*?</\1>", "", content)
	t = re.sub(r"(?s)<[^>]+>", "\n", t)
	t = html.unescape(t).replace("\xa0", " ").replace("\r", "")
	t = re.sub(r"[ \t]+", " ", t)
	t = re.sub(r"\s*\n\s*", "\n", t).strip()
	t = re.sub(r"\n:\s*\n", ": ", t)
	# "Member since :" with the value on the next line (a value holding a colon is a label of its own)
	return re.sub(r"(?m)^([A-Za-z][A-Za-z ]{2,40}?) :\n([^:\n]+)$", r"\1: \2", t)


def _clean(v, cap=MAX_TEXT):
	v = re.sub(r"\s+", " ", str(v or "")).strip()
	return v[:cap] if v.lower() not in NOT_GIVEN else ""


def _split_labelled(text, labels):
	"""{label: value} for lines that start 'Label:'. Lines with no label continue the previous value."""
	by_lower = {l.lower(): l for l in labels}
	pattern = re.compile(r"^(" + "|".join(re.escape(l) for l in labels) + r")\s*:\s*(.*)$", re.I)
	out, current = {}, None
	for line in (text or "").split("\n"):
		line = line.strip()
		m = pattern.match(line)
		if m:
			current = by_lower[m.group(1).lower()]
			out[current] = m.group(2).strip()
		elif current and line:
			out[current] = (out[current] + "\n" + line).strip()
	return out


def _is_on(v):
	return str(v or "").strip().lower() in ("on", "yes", "true", "1", "checked")


def parse_website(text):
	"""{ref, source, sub_source, data, problems} for one Elementor form mail, or None if it is not one."""
	text = (text or "").replace("\r", "")
	form_part, _, meta_part = text.partition("\n---")
	form = _split_labelled(form_part, WEBSITE_FORM_LABELS)
	if "Name" not in form and "Phone Number" not in form and "Business Email" not in form:
		return None
	meta = _split_labelled(meta_part, WEBSITE_META_LABELS)

	data = {
		"full_name": _clean(form.get("Name")),
		"email": _clean(form.get("Business Email")),
		"phone": _clean(form.get("Phone Number")),
		"city": _clean(form.get("City")),
		"country": _clean(form.get("Country")),
		"product_of_interest": _clean(form.get("Product Of Interest")),
		"enquiry_message": _clean(form.get("Description"), MAX_MESSAGE),
		"page_url_enquiry_generated": _clean(meta.get("Page URL").replace("\n", "") if meta.get("Page URL") else ""),
	}
	both = _is_on(form.get("Data Consent To Respond & Market"))
	respond = both or _is_on(form.get("Data Consent To Response"))
	market = both or _is_on(form.get("Data Consent To Market"))
	data["data_consent_to_response"] = 1 if respond else 0
	data["data_consent_to_market"] = 1 if market else 0

	when = None
	if meta.get("Date") and meta.get("Time"):
		try:
			when = datetime.strptime(f"{meta['Date'].strip()} {meta['Time'].strip()}", "%B %d, %Y %I:%M %p")
		except ValueError:
			when = None
	if respond or market:
		data["consent_ip_address"] = _clean(meta.get("Remote IP"), 45)
		data["consent_user_agent"] = _clean(meta.get("User Agent"))
		data["consent_proof"] = f"Website form {data['page_url_enquiry_generated']} (email)".strip()

	problems = []
	if not (data["phone"] or data["email"]):
		problems.append("no phone or email found in the mail")
	key = "|".join([data["email"], data["phone"], meta.get("Date", ""), meta.get("Time", ""), data["page_url_enquiry_generated"]])
	return {
		"ref": "web-" + hashlib.sha1(key.encode()).hexdigest()[:24],
		"source": "Website",
		"sub_source": "Direct Enquiry",
		"data": {k: v for k, v in data.items() if v not in ("", None)},
		"when": when,
		"problems": problems,
	}


FORM2_LABELS = (
	"Product Interested In",
	"Company / Business Name",
	"Company Name",
	"Business Email",
	"Phone Number",
	"Data Consent To Respond & Market",
	"Data Consent To Respond",
	"Data Consent To Market",
	"Ready to Import?",
	"Enquired About",
	"Submitted From",
	"Subject",
	"Name",
	"Email",
	"Number",
	"City",
	"Country",
	"Message",
)


def _split_inline(text, labels):
	"""{label: value} where each 'Label:' starts a value that runs to the next label. Works for one line per
	field and for a whole form flattened into one wrapped paragraph."""
	# a label may wrap across a line break ("Data Consent\nTo Market:"), so spaces inside it match any whitespace
	pattern = re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(l).replace(r"\ ", r"\s+") for l in labels) + r")\s*:", re.I)
	by_lower = {l.lower(): l for l in labels}
	hits = list(pattern.finditer(text))
	out = {}
	for i, m in enumerate(hits):
		end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
		key = by_lower[re.sub(r"\s+", " ", m.group(1)).lower()]
		out.setdefault(key, re.sub(r"\s+", " ", text[m.end() : end]).strip())
	return out


def parse_website_form(text, subject="", received_on=None):
	"""Home-page, contact-page and landing-page forms (visitor's address is the sender). None if it is no form."""
	text = (text or "").replace("\r", "")
	f = _split_inline(text, FORM2_LABELS)
	email = _clean(f.get("Business Email") or f.get("Email"))
	phone = re.sub(r"[^\d+]", "", f.get("Phone Number") or f.get("Number") or "")
	if "Name" not in f or not (email or phone):
		return None

	consent_text = [f.get(k, "") for k in ("Data Consent To Respond & Market", "Data Consent To Respond", "Data Consent To Market")]
	both = f.get("Data Consent To Respond & Market", "").lower().startswith("consented")
	respond = both or f.get("Data Consent To Respond", "").lower().startswith("consented")
	market = both or f.get("Data Consent To Market", "").lower().startswith("consented")

	# "Submitted From" holds the form name and then the page address (the page address may be missing)
	sub = f.get("Submitted From", "")
	url = (re.search(r"https?://\S+", sub) or re.search(r"https?://\S+", text) or [None])[0] if (sub or text) else None
	form_name = _clean(re.sub(r"https?://\S+", "", sub))
	if not form_name:
		form_name = re.sub(r"\s+", " ", subject or "").split("\u2013")[0].split(" - ")[0].strip()

	product = _clean(f.get("Product Interested In") or f.get("Subject"))
	message = _clean(re.sub(r"-{5,}", " ", f.get("Message") or ""), MAX_MESSAGE)
	extra = []
	if _clean(f.get("Enquired About")):
		extra.append(f"Enquired about: {_clean(f['Enquired About'])}")
	if _clean(f.get("Ready to Import?")):
		extra.append(f"Ready to import: {_clean(f['Ready to Import?'])}")
	if form_name:
		extra.append(f"Form: {form_name}")
	data = {
		"full_name": _clean(f.get("Name")),
		"email": email.lower() if email else "",
		"phone": phone,
		"business_name": _clean(f.get("Company / Business Name") or f.get("Company Name")),
		"city": _clean(f.get("City")),
		"country": _clean(f.get("Country")),
		"product_of_interest": product,
		"enquiry_message": "\n".join(x for x in [message] + extra if x)[:MAX_MESSAGE],
		"page_url_enquiry_generated": (url or "").rstrip(".,)"),
		"data_consent_to_response": 1 if respond else 0,
		"data_consent_to_market": 1 if market else 0,
	}
	if respond or market:
		data["consent_proof"] = f"Website form '{form_name}' (email, {received_on or ''})".replace(", )", ")")
	problems = []
	if not (phone or email):
		problems.append("no phone or email found in the mail")
	key = "|".join([email, phone, product, message[:200], str(received_on or "")])
	return {
		"ref": "web2-" + hashlib.sha1(key.encode()).hexdigest()[:24],
		"source": "Website",
		"sub_source": "Direct Enquiry",
		"data": {k: v for k, v in data.items() if v not in ("", None)},
		"when": None,
		"problems": problems,
	}


_IM_SKIP_LABELS = {"email", "click to call", "mobile", "regards", "hi"}


def parse_indiamart(text, subject="", sender=""):
	"""{ref, source, sub_source, data, problems} for one IndiaMART buyer mail, or None if it is not one."""
	text = (text or "").replace("\r", "")
	subject = re.sub(r"\s+", " ", subject or "").strip()
	lines = [l.strip() for l in text.split("\n") if l.strip()]

	product = ""
	m = re.search(r"(?m)^Business Enquiry for (.+)$", text)
	if m:
		product = m.group(1).strip()
	if not product:
		m = re.match(r"^Enquiry for (.+?) from .+? via IndiaMART$", subject) or re.match(r"^(.+?) Enquiry by Phone\b", subject)
		product = m.group(1).strip() if m else ""

	name, name_idx = "", -1
	for i, l in enumerate(lines):
		if re.match(r"^Regards,?$", l) and i + 1 < len(lines):
			name, name_idx = lines[i + 1], i + 1
			break

	phone = ""
	m = re.search(r"(?:Click to call|Mobile)\s*:\s*\n?\s*(\+?\d[\d\-\s()]{6,}\d)", text)
	if m:
		phone = re.sub(r"[\s()]", "", m.group(1))
	email = ""
	m = re.search(r"(?m)^Email[ \t]*:[ \t]*\n?[ \t]*(\S+@\S+)[ \t]*$", text)
	if m:
		email = m.group(1).strip().lower()

	city = state = country = business = pincode = ""
	if name_idx >= 0:
		for l in lines[name_idx + 1 : name_idx + 8]:
			if re.match(r"^[^:()@\d][^:()@]*,[^:()@]*$", l):
				parts = [p.strip() for p in l.split(",") if p.strip()]
				if len(parts) >= 3:
					# [company, ...] city, state, country: the last three parts are always place
					city, state, country = parts[-3], parts[-2], parts[-1]
					business = ", ".join(parts[:-3])
				elif len(parts) == 2:
					city, country = parts
				m = re.match(r"^(.*?)\s*-\s*(\d{5,6})$", city)
				if m:
					city, pincode = m.group(1).strip(), m.group(2)
				break
		else:
			# Export buyers: the place line is a lone country ("Bhutan"). Kept in `city`; saving moves it to
			# Country when ERP has such a country.
			for l in lines[name_idx + 1 : name_idx + 8]:
				if re.match(r"^[A-Za-z][A-Za-z .'\-]{1,40}$", l) and l != name and l.lower() not in ("call", "chat"):
					city = l
					break

	details = []
	for label, value in re.findall(r"(?m)^([A-Z][A-Za-z ]{2,40}?)[ \t]*:[ \t]*(\S.*)$", text):
		if label.strip().lower() in _IM_SKIP_LABELS:
			continue
		details.append(f"{label.strip()}: {_clean(value)}")
	m = re.search(r"(?m)^Buyer Searched for (.+)$", text)
	if m:
		details.append(f"Buyer searched for: {_clean(m.group(1))}")
	message = "\n".join([f"Product: {product}"] + details if product else details)

	if not (product or name or phone):
		return None

	local = sender_address(sender).partition("@")[0]
	m = re.search(r"-(\d{6,})-\d+-\d+$", local)
	data = {
		"full_name": _clean(name),
		"phone": phone,
		"email": email,
		"city": _clean(city),
		"state": _clean(state),
		"country": _clean(country),
		"business_name": _clean(business),
		"pincode": pincode,
		"product_of_interest": _clean(product),
		"subject": _clean(subject),
		"enquiry_message": message[:MAX_MESSAGE],
	}
	problems = []
	if not phone:
		problems.append("no phone found in the mail")
	if not m:
		problems.append("no IndiaMART query id in the sender address")
	return {
		"ref": m.group(1) if m else "im-" + hashlib.sha1((subject + text[:500]).encode()).hexdigest()[:24],
		"source": "Indiamart-Enquiry",
		"sub_source": "Call" if re.search(r"Enquiry by Phone", subject) else "Direct Enquiry",
		"data": {k: v for k, v in data.items() if v not in ("", None)},
		"when": None,
		"problems": problems,
	}


def parse_indiamart_missed_call(text, subject="", received_on=None):
	"""IndiaMART 'You missed a business call' alert: the buyer's name, number, place and company."""
	text = (text or "").replace("\r", "")
	if "missed a business call" not in text.lower():
		return None
	section = text.partition("About the buyer")[2].partition("Never Miss Out")[0]
	f = _split_labelled(section, ("Name", "Caller Number", "Location", "Time of call", "Company"))
	phone = re.sub(r"[^\d+]", "", f.get("Caller Number", ""))
	city = state = ""
	parts = [p.strip() for p in f.get("Location", "").split(",") if p.strip()]
	if len(parts) >= 2:
		city, state = parts[0], parts[-1]
	elif parts:
		city = parts[0]

	when = None
	call_time = _clean(f.get("Time of call"))
	if received_on and call_time:
		try:
			when = datetime.combine(received_on, datetime.strptime(call_time, "%I:%M %p").time())
		except ValueError:
			when = None
	product = re.sub(r"^\W+", "", re.sub(r"\s*Enquiry awaiting you.*$", "", re.sub(r"\s+", " ", subject or ""))).strip()
	message = "\n".join(
		["Missed IndiaMART call (buyer did not get through)"]
		+ ([f"Product (from the mail subject, may be cut short): {product}"] if product else [])
		+ ([f"Time of call: {call_time}"] if call_time else [])
	)
	data = {
		"full_name": _clean(f.get("Name")),
		"phone": phone,
		"business_name": _clean(f.get("Company")),
		"city": city,
		"state": state,
		"subject": _clean(subject),
		"enquiry_message": message,
	}
	problems = [] if phone else ["no caller number found in the mail"]
	key = "|".join([phone, call_time, str(received_on or "")])
	return {
		"ref": "imcall-" + hashlib.sha1(key.encode()).hexdigest()[:20],
		"source": "Indiamart-Enquiry",
		"sub_source": "Call",
		"data": {k: v for k, v in data.items() if v not in ("", None)},
		"when": when,
		"problems": problems,
	}


_MSG_DATE = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{1,2}:\d{2} [ap]m$", re.I)


def parse_indiamart_buyer_message(text, subject="", sender="", received_on=None):
	"""IndiaMART 'You have a new message from <buyer>' mail (its subject starts with 'Re:'): the buyer's follow-up,
	with phone, email, city, their words and their original requirements."""
	text = (text or "").replace("\r", "")
	if "You have a new message from" not in text:
		return None
	lines = [l.strip() for l in text.split("\n") if l.strip()]

	def index(pred, start=0):
		return next((i for i in range(start, len(lines)) if pred(lines[i])), -1)

	i_from = index(lambda l: l.startswith("You have a new message from"))
	i_regarding = index(lambda l: l.lower() == "regarding", i_from)
	who = [l for l in lines[i_from + 1 : i_regarding if i_regarding > 0 else i_from + 4] if l != ","]
	name, company = (who + ["", ""])[:2]
	i_date = index(lambda l: bool(_MSG_DATE.match(l)), max(i_regarding, 0))
	product = lines[i_regarding + 1] if 0 <= i_regarding < len(lines) - 1 else ""
	buyer_words = " ".join(lines[i_regarding + 2 : i_date]) if 0 <= i_regarding < i_date else ""
	i_regards = index(lambda l: re.match(r"^Regards,?$", l) is not None, max(i_date, 0))
	i_req = index(lambda l: l.lower() == "original requirements", max(i_regards, 0))
	contact = lines[i_regards + 1 : i_req if i_req > 0 else i_regards + 8] if i_regards >= 0 else []
	phone = next((re.sub(r"[\s()]", "", l) for l in contact if re.match(r"^\+?\d[\d\-\s()]{7,}\d$", l)), "")
	email = next((l.strip().lower() for l in contact if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", l.strip())), "")
	where = next((l for l in contact[1:] if not re.match(r"^[\+\d]", l) and "@" not in l and "\U0001F4E7" not in l and l != "\u2709"), "")
	parts = [p.strip() for p in where.split(",") if p.strip()]
	city = parts[0] if parts else ""
	state = parts[1] if len(parts) > 1 else ""

	req = []
	if i_req >= 0:
		for l in lines[i_req + 1 :]:
			if l.startswith("Note:"):
				break
			m = re.match(r"^([A-Z][A-Za-z /]{1,40}):\s*(.*)$", l)
			if m:
				req.append([m.group(1).strip(), m.group(2).strip()])
			elif req:
				req[-1][1] = (req[-1][1] + " " + l).strip()
	req_lines = [f"{k}: {_clean(v)}" for k, v in req if _clean(v)]
	product = product or next((v for k, v in req if k.lower() == "product name"), "")

	when = None
	if i_date >= 0 and received_on:
		try:
			year = received_on.year if hasattr(received_on, "year") else int(str(received_on)[:4])
			when = datetime.strptime(f"{lines[i_date]} {year}", "%b %d, %I:%M %p %Y")
		except ValueError:
			when = None
	message = "\n".join(
		["Buyer message on IndiaMART"]
		+ ([f"Product: {_clean(product)}"] if _clean(product) else [])
		+ ([f"Buyer wrote: {_clean(buyer_words, MAX_MESSAGE)}"] if _clean(buyer_words) else [])
		+ req_lines
	)[:MAX_MESSAGE]
	data = {
		"full_name": _clean(name),
		"business_name": _clean(company),
		"phone": phone,
		"email": email,
		"city": _clean(city),
		"state": _clean(state),
		"product_of_interest": _clean(product),
		"subject": _clean(subject),
		"enquiry_message": message,
	}
	problems = []
	if not phone:
		problems.append("no phone found in the mail")
	m = re.search(r"-(\d{6,})-", sender_address(sender).partition("@")[0])
	key = "|".join([m.group(1) if m else "", buyer_words, lines[i_date] if i_date >= 0 else "", _clean(product)])
	return {
		"ref": "imm-" + hashlib.sha1(key.encode()).hexdigest()[:24],
		"source": "Indiamart-Enquiry",
		"sub_source": "Direct Enquiry",
		"data": {k: v for k, v in data.items() if v not in ("", None)},
		"when": when,
		"problems": problems,
	}


def parse_mail(kind, sender, subject, candidates, received_on=None):
	"""Try each text version of the mail (plain text, then HTML as text); keep the best parse."""
	best = None
	for text in candidates:
		if not text:
			continue
		if kind == "website":
			r = parse_website_form(text, subject, received_on) if is_form_subject(subject) else parse_website(text)
		elif sender_address(sender) == INDIAMART_CALL_SENDER:
			r = parse_indiamart_missed_call(text, subject, received_on)
		else:
			r = parse_indiamart_buyer_message(text, subject, sender, received_on) or parse_indiamart(text, subject, sender)
		if r and not r["problems"]:
			return r
		best = best or r
	return best


# ---------------------------------------------------------------- Frappe layer


def intake_enabled():
	return bool(frappe.db.get_single_value(SETTINGS, "custom_enable_email_intake"))


def log_only():
	return bool(frappe.db.get_single_value(SETTINGS, "custom_email_intake_log_only"))


def on_communication(doc, method=None):
	"""Communication after_insert. Cheap, never raises: the mail sync must not be affected."""
	try:
		if doc.get("communication_type") != "Communication" or doc.get("sent_or_received") != "Received":
			return
		if doc.get("email_account") != EMAIL_ACCOUNT:
			return
		kind = classify(doc.get("sender"), doc.get("subject"))
		if not kind or not intake_enabled():
			return
		frappe.enqueue(
			"spl_crm.integrations.email_intake.process",
			queue="short",
			communication=doc.name,
			enqueue_after_commit=True,
		)
	except Exception:
		frappe.log_error(title="spl_crm: email intake hook failed")


def _link_or_none(doctype, value):
	"""The existing record name for a Link value (case-insensitive), else None."""
	if not value:
		return None
	return frappe.db.exists(doctype, value) or frappe.db.get_value(doctype, {"name": ["like", value]}, "name")


def process(communication):
	"""Background job: one received mail -> one Enquiry (or a test-mode log line)."""
	from spl_crm.enquiry_service import create_enquiry

	comm = frappe.get_doc("Communication", communication)
	kind = classify(comm.sender, comm.subject)
	if not kind or not intake_enabled():
		return
	as_text, as_html = comm.get("text_content"), html_to_text(comm.get("content"))
	# IndiaMART's plain-text part is a template stub or a cut-down copy: its HTML is the real mail
	candidates = [as_html, as_text] if kind == "indiamart" else [as_text, as_html]
	received = get_datetime(comm.get("communication_date") or comm.creation).date()
	parsed = parse_mail(kind, comm.sender, comm.subject, candidates, received_on=received)

	raw = {
		"communication": comm.name,
		"sender": comm.sender,
		"subject": comm.subject,
		"mail_text": (as_html or as_text or "")[:8000],
	}
	if not parsed:
		name = integration_log.start(LOG_SOURCE, data=raw, request_id=comm.name)
		integration_log.fail(name, error=f"Could not read this {kind} mail; no Enquiry created. Create it by hand.")
		frappe.db.commit()
		return

	data = dict(parsed["data"])
	extra = []
	for field, doctype in (("state", "State"), ("country", "Country")):
		if data.get(field):
			found = _link_or_none(doctype, data[field])
			if found:
				data[field] = found
			else:
				extra.append(f"{field.title()} (as given): {data.pop(field)}")
	# Export buyers give only a country; the parsers leave it in `city`. Move it when ERP knows that country.
	if data.get("city") and not data.get("state") and not data.get("country"):
		as_country = _link_or_none("Country", data["city"])
		if as_country:
			data["country"] = as_country
			data.pop("city")
	if extra:
		data["enquiry_message"] = ((data.get("enquiry_message") or "") + "\n" + "\n".join(extra)).strip()
	data["enquiry_datetime"] = parsed.get("when") or comm.get("communication_date") or comm.creation
	mailbox = frappe.db.get_value("Email Account", EMAIL_ACCOUNT, "email_id")
	data["emailphone_number_enquiry_received"] = mailbox
	# "Enquiry Received By" links to Employee but its field default is the mailbox address, which is not an
	# Employee id and fails link validation in a background job. Name the mailbox's employee explicitly.
	receiver = frappe.db.get_value("Employee", {"user_id": mailbox}, "name") if mailbox else None
	if receiver:
		data["enquiry_received_by"] = receiver
	raw["parsed"] = {k: v for k, v in parsed.items() if k != "when"}

	if log_only():
		name = integration_log.start(LOG_SOURCE, data=raw, request_id=comm.name)
		integration_log.complete(name, output={"test_mode": True, "would_create": {"source": parsed["source"], "ref": parsed["ref"], "data": data}})
		frappe.db.commit()
		return

	try:
		enquiry = create_enquiry(parsed["source"], parsed["ref"], data, raw, sub_source=parsed["sub_source"])
	except Exception:
		return  # create_enquiry logged the failure and the payload in a Failed Integration Request

	frappe.db.set_value("Communication", comm.name, {"reference_doctype": "Enquiry", "reference_name": enquiry}, update_modified=False)
	if parsed["problems"]:
		frappe.db.set_value("Enquiry", enquiry, "sync_error", "Email parse: " + "; ".join(parsed["problems"]) + ". Check the mail text in raw payload.", update_modified=False)
	frappe.db.commit()
