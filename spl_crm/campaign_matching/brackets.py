"""Brackets in the AND box: "any one of these is enough" (pure Python, no Frappe).

	(Madhya Pradesh, Uttar Pradesh), copy     one of the two states, and copy
	(assam, tripura), (xerox, canon)          one from each bracket

Items outside brackets stay compulsory. Each bracket, and each item outside one, is a "group": a party needs at least one
keyword of every group. Brackets mean nothing special in the OR box, where one word is already enough.
"""

import re

from spl_crm.campaign_matching import tokenizer as tk


def split_groups(raw):
	"""The AND box as a list of groups of item texts. A plain item is a group of one. Brackets inside quotes are text."""
	text = "" if raw is None else str(raw)
	groups, group, item = [], None, []
	quote = None

	def flush():
		value = "".join(item).strip()
		item.clear()
		if not value:
			return
		if group is None:
			groups.append([value])
			return
		if tk.split_not(value)[1]:
			raise tk.KeywordError(f"NOT cannot be used inside a bracket: {value}. Put it outside the bracket.")
		group.append(value)

	closed = False  # just after ")": only a comma or a new line may follow
	for ch in text:
		if quote:
			item.append(ch)
			if ch == quote:
				quote = None
			continue
		if closed and not ch.isspace() and ch not in ",\r\n":
			raise tk.KeywordError("Put a comma after the closing bracket.")
		if ch in "\"\u201c" and not "".join(item).strip():
			quote = "\u201d" if ch == "\u201c" else ch
			item.append(ch)
		elif ch == "(":
			if group is not None:
				raise tk.KeywordError("A bracket cannot be inside another bracket.")
			if "".join(item).strip():
				raise tk.KeywordError(f"Put a comma before the opening bracket, after: {''.join(item).strip()}")
			group = []
		elif ch == ")":
			if group is None:
				raise tk.KeywordError("There is a closing bracket without an opening one.")
			flush()
			if not group:
				raise tk.KeywordError("A bracket is empty.")
			groups.append(group)
			group, closed = None, True
		elif ch in ",\r\n":
			flush()
			closed = False
		else:
			item.append(ch)
	if group is not None:
		raise tk.KeywordError("A bracket is not closed.")
	flush()
	return groups


def parse_search(and_text, or_text):
	"""Read both boxes. Returns (and_keywords, or_keywords, not_keywords, groups).

	and_keywords is every wanted word of the AND box, bracket words included. groups is a list of tuples of indexes into
	it: a party needs at least one keyword of every group. Raises tk.KeywordError with a message safe to show.
	"""
	and_kws, index, groups, and_not, alternatives = [], {}, [], [], set()
	for items in split_groups(and_text):
		members = []
		for value in items:
			plain, negated = tk.split_not(value)
			and_not += negated
			for kw in tk.parse_keywords(",".join(plain)):
				if kw.words not in index:
					index[kw.words] = len(and_kws)
					and_kws.append(kw)
				if index[kw.words] not in members:
					members.append(index[kw.words])
		if not members:
			continue  # a NOT item
		if len(members) > 1:
			alternatives.update(and_kws[i].words for i in members)
		if tuple(members) not in groups:
			groups.append(tuple(members))

	or_plain, or_not = tk.split_not(or_text)
	or_all = tk.parse_keywords(",".join(or_plain))
	required = {and_kws[g[0]].words for g in groups if len(g) == 1}
	both = [k.text for k in or_all if k.words in alternatives - required]
	if both:
		raise tk.KeywordError("Keep these in one place, either inside the AND bracket or in the OR box: " + ", ".join(both))
	or_kws = [k for k in or_all if k.words not in index]
	not_kws = tk.parse_keywords(",".join(and_not + or_not))
	clash = {k.words for k in and_kws + or_kws} & {k.words for k in not_kws}
	if clash:
		raise tk.KeywordError("A keyword cannot be both wanted and NOT: " + ", ".join(" ".join(w) for w in sorted(clash)))
	tk.check_query(and_kws, or_kws, not_kws)
	return and_kws, or_kws, not_kws, groups


def score(found, n_and, groups):
	"""How many of the things asked for were met: one per group of the AND box, one per OR keyword."""
	return sum(any(i in found for i in g) for g in groups) + sum(1 for i in found if i >= n_and)
