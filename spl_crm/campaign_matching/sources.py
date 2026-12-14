"""What is searchable, and which party (Customer / Lead / Enquiry) each record belongs to.

A *party* is a Customer, a Lead or (when an Enquiry has neither) the Enquiry itself. A Lead that has become a Customer
(Lead.customer) belongs to that Customer, so one real-world party is one search row.

Every source turns rows of one doctype into Record tuples: which parties they belong to ("refs"), and the text fields
to index. The same code serves the full build (keyset pages), the per-party re-index and the result evidence, so the
three can never disagree. Raw SQL only; no documents are loaded and no hooks run.
"""

import re
from collections import namedtuple

import frappe

# bit per module in the posting mask
LEAD, CUSTOMER, QUOTATION, OPPORTUNITY, ENQUIRY, ADDRESS, CONTACT, NOTES = 1, 2, 4, 8, 16, 32, 64, 128
CALLS = 256  # reserved: Call Log summaries / transcripts (later phase)

MODULE_LABELS = {
	LEAD: "Lead",
	CUSTOMER: "Customer",
	QUOTATION: "Quotation",
	OPPORTUNITY: "Opportunity",
	ENQUIRY: "Enquiry",
	ADDRESS: "Address",
	CONTACT: "Contact",
	NOTES: "Notes / Comments",
	CALLS: "Call Log",
}

CHUNK = 4000
PARTY_TYPES = ("Customer", "Lead", "Enquiry")
_PHONE_NAME = re.compile(r"phone|mobile|whatsapp|contact_no|fax|^from$|^to$")

# one text value of a record: (label shown to the user, text, is_phone, module bit or 0)
# Old-CRM history fields (custom_old_crm_updates, ...) are counted under "Notes and Comments", not under the module itself.
Field = namedtuple("Field", "label text phone bit", defaults=(0,))  # bit 0 = the source's own module
# refs: [(doctype, name)] the record points at; record: its own name; fields: [Field]
Record = namedtuple("Record", "refs record fields")


def _q(names):
	return ",".join(f"`{n}`" for n in names)


def _in(values):
	return ",".join(["%s"] * len(values))


_columns_cache = {}


def _existing(doctype, wanted):
	cols = _columns_cache.get(doctype)
	if cols is None:
		cols = _columns_cache[doctype] = set(frappe.db.get_table_columns(doctype))
	return [c for c in wanted if c in cols]


# Every text-holding field of the main doctypes is searched (curated list + all fields of these types). Dates, times,
# numbers, ticks and files are never searched.
TEXT_TYPES = (
	"Data", "Small Text", "Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor", "Select", "Link",
	"Dynamic Link", "Phone", "Read Only", "Code", "JSON", "Autocomplete",
)
# a Link to one of these holds only an ID such as CRM-LEAD-2026-00012 or C000123: searching it would make "lead" match
# every record, so those links are skipped (the curated list still reads the ones that matter)
ID_LINK_TARGETS = frozenset((
	"Lead", "Customer", "Opportunity", "Quotation", "Enquiry", "Contact", "Address", "Prospect", "User", "Employee",
	"Sales Person", "Supplier", "Sales Order", "Delivery Trip", "Driver", "Transporter", "Project", "Item", "Company",
	"Cost Center",
))
# our own company / accounting set-up values that are the same on every record: searching them would match everything
NOISE_FIELDS = frozenset(
	"""naming_series company currency price_list_currency selling_price_list default_price_list default_currency letter_head
	language amended_from tc_name taxes_and_charges shipping_rule incoterm cost_center project order_type apply_discount_on
	scan_barcode payment_terms_template payment_terms tax_category tax_withholding_category tax_withholding_group
	default_bank_account loyalty_program loyalty_program_tier represents_company company_address company_address_display
	company_contact_person company_gstin last_scanned_warehouse select_print_heading coupon_code auto_repeat""".split()
)
_text_cache = {}


def text_columns(doctype):
	"""Names of every searchable text column of a doctype: standard and custom fields of TEXT_TYPES, minus NOISE_FIELDS."""
	cols = _text_cache.get(doctype)
	if cols is None:
		ph = _in(TEXT_TYPES)
		rows = frappe.db.sql(
			f"select fieldname, fieldtype, options from `tabDocField` where parent=%s and fieldtype in ({ph}) "
			f"union select fieldname, fieldtype, options from `tabCustom Field` where dt=%s and fieldtype in ({ph})",
			[doctype] + list(TEXT_TYPES) + [doctype] + list(TEXT_TYPES),
		)
		cols = _text_cache[doctype] = [
			name
			for name, ftype, options in rows
			if name
			and name not in NOISE_FIELDS
			and ftype != "Dynamic Link"
			and not (ftype == "Link" and (options or "").strip() in ID_LINK_TARGETS)
		]
	return cols


def label_of(fieldname):
	return fieldname.replace("custom_", "").replace("_", " ").strip().title()


class Child:
	def __init__(self, doctype, fields, parentfield=None, label=None):
		self.doctype, self.fields, self.parentfield = doctype, fields, parentfield
		self.label = label or doctype


class Source:
	key = ""
	doctype = ""
	bit = 0
	fields = ()
	extra = ()  # columns needed to find the party but not indexed
	children = ()
	where_base = ""  # extra fixed condition on the main table, e.g. "t.docstatus < 2"

	def refs_of(self, row):
		raise NotImplementedError

	def where_refs(self, refs):
		"""(sql, params) selecting rows whose refs intersect `refs` ({doctype: set(names)}), or None if nothing can match."""
		raise NotImplementedError

	# -- shared machinery
	@property
	def has_notes(self):
		return any("_old_crm_" in c for c in self.fields)

	all_text = True  # also search every other text field of the doctype

	def columns(self):
		wanted = list(self.fields)
		if self.all_text:
			wanted = list(dict.fromkeys(wanted + sorted(text_columns(self.doctype))))
		return _existing(self.doctype, wanted)

	def fetch(self, after=None, refs=None, limit=CHUNK, since=None):
		"""One page of Records. Full build: pass `after` (last name seen) repeatedly. Per party: pass `refs`.
		`since` keeps only rows modified at or after that datetime (the hourly catch-up)."""
		cols = self.columns()
		extra = _existing(self.doctype, self.extra)
		select = _q(["name"] + cols + [c for c in extra if c not in cols])
		cond, params = ["1=1"], []
		if self.where_base:
			cond.append(self.where_base)
		if refs is not None:
			w = self.where_refs(refs)
			if w is None:
				return [], None
			cond.append(f"({w[0]})")
			params += w[1]
		if since is not None:
			cond.append("t.modified >= %s")
			params.append(since)
		if after is not None:
			cond.append("t.name > %s")
			params.append(after)
		rows = frappe.db.sql(
			f"select {select.replace('`name`', 't.`name`', 1)} from `tab{self.doctype}` t where {' and '.join(cond)} order by t.name limit {int(limit)}",
			params,
			as_dict=True,
		)
		return self._records(rows), (rows[-1]["name"] if len(rows) == limit else None)

	def matching(self, patterns, mask, seconds=180):
		"""One scan of this table for several keywords at once. No text is transferred.

		patterns: one REGEXP per keyword. Returns [(refs, main_hits, note_hits)] for every row that matches at least one
		keyword: the raw (doctype, name) refs it belongs to, the set of keyword indexes found in its own module fields
		(main_hits) and the set found in its Old-CRM history fields, which count as Notes (note_hits).
		"""
		cols = self.columns()
		main_cols = [c for c in cols if "_old_crm_" not in c] if self.bit & mask else []
		note_cols = [c for c in cols if "_old_crm_" in c] if NOTES & mask else []
		kids = []
		if self.bit & mask:
			for ch in self.children:
				cc = _existing(ch.doctype, ch.fields)
				if cc:
					kids.append((ch, cc))
		if not main_cols and not note_cols and not kids:
			return []

		def concat(cs, alias):
			return "concat_ws(' ', " + ",".join(f"{alias}`{c}`" for c in cs) + ")"

		def part(cs, with_kids):
			"""[(sql with %s for the pattern, leading params)] the ways a row can match inside one part."""
			bits = []
			if cs:
				bits.append((f"{concat(cs, 't.')} regexp %s", []))
			if with_kids:
				for ch, cc in kids:
					pf = " and c.parentfield=%s" if ch.parentfield else ""
					bits.append(
						(
							f"exists (select 1 from `tab{ch.doctype}` c where c.parent=t.name and c.parenttype=%s{pf} "
							f"and {concat(cc, 'c.')} regexp %s)",
							[self.doctype] + ([ch.parentfield] if ch.parentfield else []),
						)
					)
			return bits

		def build(bits, pattern):
			sql, params = [], []
			for text, lead in bits:
				sql.append(text)
				params += lead + [pattern]
			return "(" + " or ".join(sql) + ")", params

		main_bits, note_bits = part(main_cols, True), part(note_cols, False)
		select_sql, select_params, where_sql, where_params = [], [], [], []
		for i, pat in enumerate(patterns):
			for tag, bits in (("m", main_bits), ("n", note_bits)):
				if bits:
					e, p = build(bits, pat)
					select_sql.append(f"{e} + 0 as f{i}{tag}")
					select_params += p
		any_pat = "|".join(f"(?:{p})" for p in patterns)
		for bits in (main_bits, note_bits):
			if bits:
				e, p = build(bits, any_pat)
				where_sql.append(e)
				where_params += p
		extra = [c for c in _existing(self.doctype, self.extra) if c != "name"]
		head = ", ".join(["t.`name`"] + [f"t.`{c}`" for c in extra])
		base = f"({self.where_base}) and " if self.where_base else ""
		sql = (
			f"set statement max_statement_time={int(seconds)} for select {head}, {', '.join(select_sql)} "
			f"from `tab{self.doctype}` t where {base}({' or '.join(where_sql)})"
		)
		rows = frappe.db.sql(sql, select_params + where_params, as_dict=True)
		self.prepare(rows)
		out = []
		for r in rows:
			main = {i for i in range(len(patterns)) if r.get(f"f{i}m")}
			notes = {i for i in range(len(patterns)) if r.get(f"f{i}n")}
			refs = self.refs_of(r)
			if refs and (main or notes):
				out.append((refs, main, notes))
		return out

	def _records(self, rows):
		if not rows:
			return []
		cols = self.columns()
		kids = self._children(rows)
		self.prepare(rows)
		out = []
		for r in rows:
			fields = [
				Field(label_of(c), r.get(c), bool(_PHONE_NAME.search(c)), NOTES if "_old_crm_" in c else 0)
				for c in cols
				if r.get(c)
			]
			for label, values in kids.get(r["name"], {}).items():
				fields += [Field(label, v, "phone" in label.lower()) for v in values if v]
			refs = self.refs_of(r)
			if refs:
				out.append(Record(refs, r["name"], fields))
		return out

	def prepare(self, rows):
		"""Hook: load anything refs_of needs for the whole page in one query."""

	def _children(self, rows):
		out = {}
		parents = [r["name"] for r in rows]
		for ch in self.children:
			cols = _existing(ch.doctype, ch.fields)
			if not cols:
				continue
			cond = "parenttype=%s and parent in (" + _in(parents) + ")"
			params = [self.doctype] + parents
			if ch.parentfield:
				cond += " and parentfield=%s"
				params.append(ch.parentfield)
			for r in frappe.db.sql(f"select parent, {_q(cols)} from `tab{ch.doctype}` where {cond}", params, as_dict=True):
				for c in cols:
					if r.get(c):
						out.setdefault(r["parent"], {}).setdefault(f"{ch.label}: {label_of(c)}", []).append(r[c])
		return out


def _ref_or(parts):
	"""Join (sql, params) fragments with OR; None when there are none."""
	parts = [p for p in parts if p]
	if not parts:
		return None
	return " or ".join(p[0] for p in parts), [x for p in parts for x in p[1]]


def _names(refs, doctype):
	return sorted(refs.get(doctype) or ())


class LeadSource(Source):
	key, doctype, bit = "lead", "Lead", LEAD
	fields = (
		"lead_name first_name middle_name last_name company_name job_title status type request_type email_id website "
		"mobile_no whatsapp_no phone phone_ext industry market_segment territory city state country lead_owner "
		"qualification_status title custom_address custom_district_name custom_pincode custom_keyword custom_segment "
		"custom_customer_type custom_product_sold_by_customer custom_lead_status custom_sales_lead_status "
		"custom_potential_association custom_product_wise_opportunity custom_printer_model_info custom_remark_by_soasm "
		"custom_remark_by_bdm utm_source utm_campaign utm_medium custom_gstin custom_sales_person_name custom_area "
		"custom_data_source custom_description custom_lead_status_list custom_customer_status custom_product_interested "
		"custom_detailed_lead_source custom_b2b__b2c custom_opportunity_details custom_state custom_city "
		"custom_old_crm_enquiry_message custom_old_crm_industry custom_old_crm_comments custom_old_crm_updates "
		"custom_old_crm_quotes custom_old_crm_activites custom_old_visit_data"
	).split()
	extra = ("customer",)
	children = (
		Child("Select Marketing Keywords", ["select_marketing_keywords"], "custom_marketing_keywords", "Marketing Keyword"),
		Child("Customer Lead Class", ["lead_class"], "custom_lead_class", "Lead Class"),
		Child("Customer Business Vertical", ["business_vertical"], "custom_business_vertical", "Business Vertical"),
	)

	def refs_of(self, r):
		return [("Lead", r["name"])]

	def where_refs(self, refs):
		names = _names(refs, "Lead")
		return (f"t.name in ({_in(names)})", names) if names else None


class CustomerSource(Source):
	key, doctype, bit = "customer", "Customer", CUSTOMER
	fields = (
		"customer_name alias customer_type customer_group territory market_segment industry website mobile_no email_id "
		"tax_id pan gstin primary_address customer_details custom_customer_name_city custom_mstate custom_region "
		"custom_district custom_village custom_street custom_zone custom_post_code custom_mobile_phone "
		"custom_primary_phone custom_business_industry custom_business_type custom_customer_status custom_b2b__b2c "
		"custom_brand custom_customer_code custom_customer_profile custom_country custom_state custom_city custom_area "
		"custom_additional_info custom_dealer_performance custom_billing_status custom_sales_person "
		"custom_old_crm_comments custom_old_crm_quotes"
	).split()
	children = (
		Child("Customer Lead Class", ["lead_class"], "custom_lead_class", "Lead Class"),
		Child("Customer Business Vertical", ["business_vertical"], "custom_business_vertical", "Business Vertical"),
	)

	def refs_of(self, r):
		return [("Customer", r["name"])]

	def where_refs(self, refs):
		names = _names(refs, "Customer")
		return (f"t.name in ({_in(names)})", names) if names else None


class _PartyLinked(Source):
	"""Quotation / Opportunity: the party is a (type, name) pair on the document itself."""

	type_field = party_field = ""

	def refs_of(self, r):
		t, n = r.get(self.type_field), r.get(self.party_field)
		return [(t, n)] if t and n else []

	def where_refs(self, refs):
		parts = []
		for t in ("Customer", "Lead", "Prospect"):
			names = _names(refs, t)
			if names:
				parts.append((f"(t.`{self.type_field}`=%s and t.`{self.party_field}` in ({_in(names)}))", [t] + names))
		return _ref_or(parts)


class QuotationSource(_PartyLinked):
	key, doctype, bit = "quotation", "Quotation", QUOTATION
	type_field, party_field = "quotation_to", "party_name"
	where_base = "t.docstatus < 2"
	fields = (
		"title customer_name status order_type customer_group territory source campaign address_display contact_display "
		"contact_mobile contact_email order_lost_reason tax_id enq_det shipping_address custom_sales_person_name "
		"custom_country custom_state custom_city custom_area custom_order_ref_no custom_contract_no custom_sale_type "
		"custom_email_id custom_address_line_1 custom_address_line_2 custom_contact_no custom_old_crm_items "
		"custom_old_crm_comments custom_old_crm_updates"
	).split()
	extra = ("quotation_to", "party_name")
	children = (Child("Quotation Item", ["item_code", "item_name", "description", "item_group", "brand"], "items", "Item"),)


class OpportunitySource(_PartyLinked):
	key, doctype, bit = "opportunity", "Opportunity", OPPORTUNITY
	type_field, party_field = "opportunity_from", "party_name"
	fields = (
		"title customer_name status opportunity_type source opportunity_owner sales_stage customer_group industry "
		"market_segment website city state country territory campaign order_lost_reason job_title contact_email "
		"contact_mobile whatsapp phone address_display contact_display custom_country custom_state custom_city custom_area "
		"custom_remark custom_classification custom_sales_person_name custom_items_in_opportunity "
		"custom_opportunity_details custom_opportunity_rating custom_zone custom_op_stage custom_product_vertical "
		"custom_what_next_action custom_opportunity_data custom_old_crm_comments custom_op_type custom_invoice_number"
	).split()
	extra = ("opportunity_from", "party_name")
	children = (Child("Opportunity Item", ["item_code", "item_name", "description", "item_group", "brand"], "items", "Item"),)


class EnquirySource(Source):
	key, doctype, bit = "enquiry", "Enquiry", ENQUIRY
	fields = (
		"full_name business_name phone whatsapp_no email gst_no address city state zone country status stage subject "
		"source sub_source campaign campaign_source campaign_type enquiry_message product_of_interest product_hot_list "
		"product_vertical printer_model probable_requirement_type quantity_required enquiry_type enquiry_medium "
		"primary_phone_extra whatsapp_no_extra alt_phone alt_email pincode match_status op_nature opportunity_details "
		"what_next_action application enquiry_purpose lost_reason other_reason_for_loss op1_product op2_product "
		"op3_product op4_product utm_source utm_campaign utm_content utm_term new_old_enquiry managers_comments "
		"managers_followup shipped_to_address rcs_message emailphone_number_enquiry_received"
	).split()
	extra = ("lead", "matched_customer")

	def refs_of(self, r):
		if r.get("lead"):
			return [("Lead", r["lead"])]
		if r.get("matched_customer"):
			return [("Customer", r["matched_customer"])]
		return [("Enquiry", r["name"])]

	def where_refs(self, refs):
		parts = []
		leads, customers, enq = _names(refs, "Lead"), _names(refs, "Customer"), _names(refs, "Enquiry")
		if leads:
			parts.append((f"t.lead in ({_in(leads)})", leads))
		if customers:
			parts.append((f"t.matched_customer in ({_in(customers)})", customers))
		if enq:
			parts.append((f"t.name in ({_in(enq)})", enq))
		return _ref_or(parts)


class _DynamicLinked(Source):
	"""Address / Contact: linked to Customers and Leads through Dynamic Link rows."""

	def prepare(self, rows):
		names = [r["name"] for r in rows]
		links = {}
		for l in () if not names else frappe.db.sql(
			f"select parent, link_doctype, link_name from `tabDynamic Link` where parenttype=%s and link_doctype in ('Customer','Lead') and parent in ({_in(names)})",
			[self.doctype] + names,
			as_dict=True,
		):
			links.setdefault(l["parent"], []).append((l["link_doctype"], l["link_name"]))
		for r in rows:
			r["_refs"] = links.get(r["name"], [])

	def refs_of(self, r):
		return r.get("_refs", [])

	def where_refs(self, refs):
		parts = []
		for t in ("Customer", "Lead"):
			names = _names(refs, t)
			if names:
				parts.append((f"(link_doctype=%s and link_name in ({_in(names)}))", [t] + names))
		w = _ref_or(parts)
		if not w:
			return None
		return f"t.name in (select parent from `tabDynamic Link` where parenttype=%s and ({w[0]}))", [self.doctype] + w[1]


class AddressSource(_DynamicLinked):
	key, doctype, bit = "address", "Address", ADDRESS
	fields = "address_title address_type address_line1 address_line2 city county state country pincode email_id phone gstin custom_territory custom_mstate".split()


class ContactSource(_DynamicLinked):
	key, doctype, bit = "contact", "Contact", CONTACT
	fields = "first_name middle_name last_name full_name email_id status salutation designation gender phone mobile_no company_name department".split()
	children = (
		Child("Contact Email", ["email_id"], "email_ids", "Email"),
		Child("Contact Phone", ["phone"], "phone_nos", "Phone"),
	)


class CallLogSource(_DynamicLinked):
	"""Sales calls linked to a Customer or Lead (HR calls link to Employees / Job Applicants and are left out)."""

	key, doctype, bit = "calllog", "Call Log", CALLS
	fields = (
		"from to summary type_of_call medium status custom_contact_name custom_caller_name custom_call_summary "
		"custom_transcript custom_ai_summary custom_next_step custom_ai_insights custom_manager_feedback "
		"custom_training_need custom_detailed_action custom_call_category custom_interest_level custom_source "
		"custom_linked_party custom_call_type"
	).split()


def parties_of_docs(doctype, names):
	"""{name: (party doctype, party name)} for Opportunity / Quotation / Enquiry documents (used by comments and notes)."""
	if not names:
		return {}
	if not names:
		return {}
	if doctype in ("Lead", "Customer"):
		return {n: (doctype, n) for n in names}
	if doctype == "Opportunity":
		cols = "opportunity_from, party_name"
	elif doctype == "Quotation":
		cols = "quotation_to, party_name"
	elif doctype == "Enquiry":
		rows = frappe.db.sql(f"select name, lead, matched_customer from `tabEnquiry` where name in ({_in(names)})", names, as_dict=True)
		return {
			r["name"]: ("Lead", r["lead"]) if r["lead"] else ("Customer", r["matched_customer"]) if r["matched_customer"] else ("Enquiry", r["name"])
			for r in rows
		}
	else:
		return {}
	rows = frappe.db.sql(f"select name, {cols} from `tab{doctype}` where name in ({_in(names)})", names)
	return {r[0]: (r[1], r[2]) for r in rows if r[1] and r[2]}


def docs_of_refs(doctype, refs):
	"""Names of Opportunity / Quotation / Enquiry documents that belong to the given refs (inverse of parties_of_docs)."""
	if doctype in ("Opportunity", "Quotation"):
		src = OpportunitySource() if doctype == "Opportunity" else QuotationSource()
		w = src.where_refs(refs)
		if not w:
			return []
		return [r[0] for r in frappe.db.sql(f"select t.name from `tab{doctype}` t where {w[0]}", w[1])]
	if doctype == "Enquiry":
		w = EnquirySource().where_refs(refs)
		if not w:
			return []
		return [r[0] for r in frappe.db.sql(f"select t.name from `tabEnquiry` t where {w[0]}", w[1])]
	return []


NOTE_DOCTYPES = ("Lead", "Customer", "Opportunity", "Quotation", "Enquiry")


class CommentSource(Source):
	"""Comments typed on Lead / Customer / Opportunity / Quotation / Enquiry."""

	key, doctype, bit = "comment", "Comment", NOTES
	fields = ("content",)
	all_text = False
	extra = ("reference_doctype", "reference_name")
	where_base = f"t.comment_type='Comment' and t.reference_doctype in ({','.join(repr(d) for d in NOTE_DOCTYPES)})"

	def prepare(self, rows):
		by_type = {}
		for r in rows:
			by_type.setdefault(r["reference_doctype"], set()).add(r["reference_name"])
		self._map = {t: parties_of_docs(t, sorted(n)) for t, n in by_type.items()}

	def refs_of(self, r):
		p = self._map.get(r["reference_doctype"], {}).get(r["reference_name"])
		return [p] if p else []

	def where_refs(self, refs):
		parts = []
		for dt in NOTE_DOCTYPES:
			names = _names(refs, dt) if dt in ("Lead", "Customer") else docs_of_refs(dt, refs)
			if names:
				parts.append((f"(t.reference_doctype=%s and t.reference_name in ({_in(names)}))", [dt] + names))
		return _ref_or(parts)


class NoteSource(Source):
	"""CRM Note rows (child table, no name column) on Leads and Opportunities."""

	key, doctype, bit = "note", "CRM Note", NOTES

	def matching(self, patterns, mask, seconds=180):
		if not (NOTES & mask):
			return []
		flags = ", ".join(f"(note regexp %s) + 0 as f{i}" for i in range(len(patterns)))
		any_pat = "|".join(f"(?:{p})" for p in patterns)
		rows = frappe.db.sql(
			f"set statement max_statement_time={int(seconds)} for select parent, parenttype, {flags} from `tabCRM Note` "
			"where parenttype in ('Lead','Opportunity') and note regexp %s",
			list(patterns) + [any_pat],
			as_dict=True,
		)
		maps = {}
		for t in ("Lead", "Opportunity"):
			maps[t] = parties_of_docs(t, sorted({r["parent"] for r in rows if r["parenttype"] == t}))
		out = []
		for r in rows:
			p = maps[r["parenttype"]].get(r["parent"])
			hits = {i for i in range(len(patterns)) if r.get(f"f{i}")}
			if p and hits:
				out.append(([p], set(), hits))
		return out

	def fetch(self, after=None, refs=None, limit=CHUNK, since=None):
		if after is not None or since is not None:
			return [], None  # read in one page; a changed note changes its parent, which the catch-up sees
		cond, params = "parenttype in ('Lead','Opportunity') and note is not null and note<>''", []
		if refs is not None:
			parts = []
			leads = _names(refs, "Lead")
			if leads:
				parts.append((f"(parenttype='Lead' and parent in ({_in(leads)}))", leads))
			opps = docs_of_refs("Opportunity", refs)
			if opps:
				parts.append((f"(parenttype='Opportunity' and parent in ({_in(opps)}))", opps))
			w = _ref_or(parts)
			if not w:
				return [], None
			cond += f" and ({w[0]})"
			params = w[1]
		rows = frappe.db.sql(f"select parent, parenttype, note from `tabCRM Note` where {cond}", params, as_dict=True)
		maps = {}
		for t in ("Lead", "Opportunity"):
			maps[t] = parties_of_docs(t, sorted({r["parent"] for r in rows if r["parenttype"] == t}))
		out = []
		for r in rows:
			p = maps[r["parenttype"]].get(r["parent"])
			if p:
				out.append(Record([p], r["parent"], [Field("Note", r["note"], False)]))
		return out, None


SOURCES = [
	LeadSource(),
	CustomerSource(),
	QuotationSource(),
	OpportunitySource(),
	EnquirySource(),
	AddressSource(),
	ContactSource(),
	CallLogSource(),
	CommentSource(),
	NoteSource(),
]
BY_KEY = {s.key: s for s in SOURCES}


# -------------------------------------------------------------------- party resolution


def lead_customers(lead_names=None):
	"""{lead: customer} for leads that became customers (all of them, or just the given leads).

	Two links say it: Customer.lead_name (the one in use here: 4,720 customers) and Lead.customer. Both are honoured."""
	out = {}
	if lead_names is None:
		for lead, cust in frappe.db.sql("select lead_name, name from `tabCustomer` where lead_name is not null and lead_name<>''"):
			out[lead] = cust
		for lead, cust in frappe.db.sql("select name, customer from `tabLead` where customer is not null and customer<>''"):
			out[lead] = cust
		return out
	names = list(lead_names)
	for i in range(0, len(names), 1000):
		part = names[i : i + 1000]
		for lead, cust in frappe.db.sql(
			f"select lead_name, name from `tabCustomer` where lead_name in ({_in(part)})", part
		):
			out[lead] = cust
		for lead, cust in frappe.db.sql(
			f"select name, customer from `tabLead` where customer is not null and customer<>'' and name in ({_in(part)})", part
		):
			out[lead] = cust
	return out


def final_party(ref, lead_map):
	"""The party a (doctype, name) ref belongs to: a converted Lead belongs to its Customer."""
	t, n = ref
	if t == "Lead" and n in lead_map:
		return ("Customer", lead_map[n])
	return (t, n)


def expand(parties):
	"""Raw refs ({doctype: set(names)}) that can belong to these final parties (Customers also own their old Leads)."""
	refs = {}
	for t, n in parties:
		refs.setdefault(t, set()).add(n)
	customers = sorted(refs.get("Customer", ()))
	for i in range(0, len(customers), 1000):
		part = customers[i : i + 1000]
		for r in frappe.db.sql(f"select name from `tabLead` where customer in ({_in(part)})", part):
			refs.setdefault("Lead", set()).add(r[0])
		for r in frappe.db.sql(
			f"select lead_name from `tabCustomer` where name in ({_in(part)}) and lead_name is not null and lead_name<>''", part
		):
			refs.setdefault("Lead", set()).add(r[0])
	return refs
