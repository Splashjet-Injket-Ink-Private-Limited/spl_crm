"""Run a Campaign Maker search directly on the live data. No index, nothing to build.

Semantics (decided with Ayush):
  AND keywords are mandatory: a party must have every one.
  OR keywords are optional: they raise the match % and the rank; if there is no AND keyword a party needs at least one.
  That is the default relation between the two boxes, "OR". The form can switch it to "AND":
    OR   (default) india + (cannon, 6505) lists: india | india,cannon | india,6505
    AND  every AND keyword and at least one OR keyword: india,cannon | india,6505   (india alone is left out)
  With only one box filled both relations behave the same.
  A bracket in the AND box means any one of its words is enough: (assam, tripura), xerox. See brackets.py.
  A keyword with several words is a phrase (adjacent, in order). Whole words only, any capitals: canon is not cannon.
  The module checkboxes limit which records and fields are looked at.
  Matching is per party: "canon" in a Quotation item and "jaipur" in the party's Address both count when both are ticked.
  A Lead that became a Customer counts as that Customer, once.

How: one scan of each ticked table with a whole-word REGEXP for all keywords at once (only ids and match flags come back,
no text). The flags are grouped per party and the AND / OR rule is applied. The rows that are shown are then re-checked
word by word on their real text (tokenizer.field_hits), which also produces the highlighted evidence, so a row is never
shown without proof. combine() is pure and tested offline.
"""

import time
from collections import namedtuple

from spl_crm.campaign_matching import brackets
from spl_crm.campaign_matching import tokenizer as tk
from spl_crm.campaign_matching.tokenizer import KeywordError

SCAN_CHUNK = 300
MAX_EVIDENCE = 3  # per keyword per party
NOTES_BIT = 128  # sources.NOTES (kept here so this module imports without Frappe)

Evidence = namedtuple("Evidence", "module record field snippet")

# The relation between the AND box and the OR box (the values of the form's "Relation between the boxes" field).
OR_RELATION = "OR"  # default: OR keywords only raise the rank
AND_RELATION = "AND"  # an OR keyword is needed as well
RELATIONS = (OR_RELATION, AND_RELATION)
OPTIONAL = OR_RELATION


def qualifies(found, n_and, n_total, relation=OPTIONAL, groups=None):
	"""Does a party that has these keyword indexes (0..n_and-1 are AND keywords, the rest OR) belong in the result?"""
	found = set(found)
	if groups is None:  # no brackets: every AND keyword is its own group
		groups = [(j,) for j in range(n_and)]
	and_ok = n_and > 0 and all(any(j in found for j in g) for g in groups)
	or_hit = any(j in found for j in range(n_and, n_total))
	if relation == AND_RELATION:
		if n_and and n_total > n_and:
			return and_ok and or_hit
		return and_ok or or_hit  # only one box is filled
	if n_and:  # "OR": the AND box is mandatory, OR words only rank
		return and_ok
	return bool(found)


def combine(states, n_and, n_total, relation=OPTIONAL, groups=None):
	"""Apply the AND / OR rule. states: {party: (set of keyword indexes found, module mask)}.

	Keywords 0..n_and-1 are the AND keywords, the rest are OR keywords. relation says how the two boxes join (see qualifies).
	Returns [(party, hits, mask)] best first.
	"""
	if groups is None:
		groups = [(j,) for j in range(n_and)]
	out = []
	for party, (hits, mask) in states.items():
		if not qualifies(hits, n_and, n_total, relation, groups):
			continue
		out.append((party, hits, mask))
	out.sort(key=lambda x: (-brackets.score(x[1], n_and, groups), x[0]))
	return out


def search(and_text, or_text, mask, max_results=1000, check_permissions=True, exclude=None, now=time.time, relation=OPTIONAL):
	"""Run one search. Returns a dict with rows, total, skipped, facets, seconds, keywords.

	exclude: {(party_type, party)} that must not appear (already picked in a Locked Campaign Maker of the same campaign).
	relation: how the AND box and the OR box join: "OR" (default) or "AND".
	"""
	import frappe

	from spl_crm.campaign_matching import rules
	from spl_crm.campaign_matching.sources import MODULE_LABELS, SOURCES, final_party, lead_customers

	t0 = now()
	if relation not in RELATIONS:
		relation = OPTIONAL
	and_kws, or_kws, not_kws, groups = brackets.parse_search(and_text, or_text)
	all_kws = list(and_kws) + list(or_kws)
	n_and = len(and_kws)
	patterns = [tk.word_pattern(k.words) for k in all_kws]

	read_mask = rules.scan_mask(mask)  # records to read; `mask` itself decides who may be picked
	raw = []  # (refs, hits, module mask) per matching row
	for src in SOURCES:
		for refs, main, notes in src.matching(patterns, read_mask):
			if main:
				raw.append((refs, main, src.bit))
			if notes:
				raw.append((refs, notes, NOTES_BIT))

	lead_refs = {n for refs, _h, _b in raw for t, n in refs if t == "Lead"}
	lead_map = lead_customers(lead_refs) if lead_refs else {}
	states = {}
	for refs, hits, bit in raw:
		for ref in refs:
			p = final_party(ref, lead_map)
			h, m = states.get(p, (set(), 0))
			h |= hits
			states[p] = (h, m | bit)
	ranked = combine(states, n_and, len(all_kws), relation, groups)
	ranked, left_out = rules.gate_party_types(ranked, mask)
	ranked, not_removed = rules.drop_excluded(ranked, banned_parties(not_kws, read_mask, {p for p, _h, _m in ranked}))
	ranked, skipped = rules.drop_locked(ranked, exclude)

	facets = {}
	for _p, _h, m in ranked:
		for bit, label in MODULE_LABELS.items():
			if m & bit:
				facets[label] = facets.get(label, 0) + 1

	rows = []
	kwmap = {i: k.words for i, k in enumerate(all_kws)}
	is_admin = frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()
	order = {p: n for n, (p, _h, _m) in enumerate(ranked)}
	for i in range(0, len(ranked), 500):
		if len(rows) >= max_results:
			break
		part = [p for p, _h, _m in ranked[i : i + 500]]
		allowed = part if (is_admin or not check_permissions) else _permitted(part)
		ev = scan(allowed, kwmap, read_mask, want=True)
		labels = _labels(allowed)
		for p in allowed:
			if len(rows) >= max_results:
				break
			found = ev.get(p, {})
			if not qualifies(found, n_and, len(all_kws), relation, groups):
				continue  # the exact word check disagrees with the scan: never show an unproven row
			rows.append(_row(p, labels.get(p), found, all_kws, n_and, groups))
	rows.sort(key=lambda r: (-r["matched_count"], order.get((r["party_type"], r["party"]), 0)))
	return {
		"rows": rows,
		"total": len(ranked),
		"skipped": skipped,
		"left_out": left_out,
		"not_removed": not_removed,
		"facets": facets,
		"seconds": round(now() - t0, 3),
		"capped": len(ranked) > len(rows),
		"keywords": [k.text for k in all_kws],
	}


def banned_parties(not_kws, read_mask, candidates):
	"""Candidates that have a NOT keyword anywhere: in the ticked modules, and always in Address and Contact.

	One whole-word scan like the main search; a hit on any NOT keyword bans the party (a converted Lead counts as its Customer).
	"""
	if not not_kws or not candidates:
		return set()
	from spl_crm.campaign_matching.sources import ADDRESS, CONTACT, SOURCES, final_party, lead_customers

	patterns = [tk.word_pattern(k.words) for k in not_kws]
	mask = read_mask | ADDRESS | CONTACT
	raw = []
	for src in SOURCES:
		for refs, main, notes in src.matching(patterns, mask):
			if main or notes:
				raw.append(refs)
	lead_refs = {n for refs in raw for t, n in refs if t == "Lead"}
	lead_map = lead_customers(lead_refs) if lead_refs else {}
	banned = set()
	for refs in raw:
		for ref in refs:
			p = final_party(ref, lead_map)
			if p in candidates:
				banned.add(p)
	return banned


def _row(party, label, found, kws, n_and, groups):
	# a bracket counts once, and its other words are not reported as missing
	total = len(groups) + len(kws) - n_and
	met = brackets.score(found, n_and, groups)
	have = [k.text for i, k in enumerate(kws) if i in found]
	miss = [" / ".join(kws[i].text for i in g) for g in groups if not any(i in found for i in g)]
	miss += [k.text for i, k in enumerate(kws) if i >= n_and and i not in found]
	places, snippets = [], []
	for i in sorted(found):
		for ev in found[i][:MAX_EVIDENCE]:
			places.append(f"{ev.module} {ev.record}: {ev.field}")
			snippets.append(f"{kws[i].text}: {ev.snippet}")
	return {
		"party_type": party[0],
		"party": party[1],
		"party_name": label or party[1],
		"matched_in": "; ".join(dict.fromkeys(places))[:1000],
		"snippet": " | ".join(snippets)[:1000],
		"words_found": ", ".join(have),
		"words_missing": ", ".join(miss),
		"matched_count": met,
		"total_count": total,
		"match_percent": round(100.0 * met / total, 1) if total else 0,
	}


def _permitted(parties):
	"""The parties the current user may open (user permissions, territory rules included)."""
	import frappe

	by_type = {}
	for t, n in parties:
		by_type.setdefault(t, []).append(n)
	ok = set()
	for t, names in by_type.items():
		if not frappe.db.exists("DocType", t) or not frappe.has_permission(t, "read"):
			continue
		got = frappe.get_list(t, filters={"name": ["in", names]}, pluck="name", limit_page_length=len(names))
		ok |= {(t, n) for n in got}
	return [p for p in parties if p in ok]


def _labels(parties):
	import frappe

	cols = {
		"Lead": "coalesce(nullif(lead_name,''), nullif(company_name,''), name)",
		"Customer": "customer_name",
		"Enquiry": "coalesce(nullif(full_name,''), nullif(business_name,''), name)",
	}
	out = {}
	by_type = {}
	for t, n in parties:
		by_type.setdefault(t, []).append(n)
	for t, names in by_type.items():
		if t in cols:
			for n, label in frappe.db.sql(
				f"select name, {cols[t]} from `tab{t}` where name in ({','.join(['%s'] * len(names))})", names
			):
				out[(t, n)] = label
	return out


def scan(parties, kwmap, mask, want=True):
	"""Read the real text of these parties and find each keyword in it.

	kwmap: {keyword index: words}. Returns {party: {keyword index: [Evidence]}}. Used for two jobs: proving phrases
	(want=False, one hit is enough) and showing where every keyword matched (want=True, a few snippets each).
	"""
	from spl_crm.campaign_matching.sources import SOURCES, expand, final_party, lead_customers

	parties = list(parties)
	result = {}
	for i in range(0, len(parties), SCAN_CHUNK):
		part = set(parties[i : i + SCAN_CHUNK])
		refs = expand(part)
		lead_map = lead_customers(refs.get("Lead") or ())
		for src in SOURCES:
			if not (src.bit & mask) and not (src.has_notes and NOTES_BIT & mask):
				continue
			after = None
			while True:
				recs, after = src.fetch(after=after, refs=refs)
				for rec in recs:
					targets = {final_party(r, lead_map) for r in rec.refs} & part
					if not targets:
						continue
					for f in rec.fields:
						fbit = f.bit or src.bit
						if not (fbit & mask):
							continue
						limit = MAX_EVIDENCE if want else 1
						need = {
							k: w
							for k, w in kwmap.items()
							if any(len(result.get(p, {}).get(k, [])) < limit for p in targets)
						}
						if not need:
							continue
						hit = tk.field_hits(f.text, need, f.phone)
						if hit:
							module = _module_label(fbit)
							for p in targets:
								slot = result.setdefault(p, {})
								for k, snip in hit.items():
									lst = slot.setdefault(k, [])
									if len(lst) < (MAX_EVIDENCE if want else 1):
										lst.append(Evidence(module, rec.record, f.label, snip))
				if after is None:
					break
	return result


def _module_label(bit):
	from spl_crm.campaign_matching.sources import MODULE_LABELS

	return MODULE_LABELS.get(bit, str(bit))
