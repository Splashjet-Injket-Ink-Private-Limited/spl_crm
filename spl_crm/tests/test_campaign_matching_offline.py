"""Offline tests for Campaign Maker: tokenizer rules, the whole-word pattern and the AND / OR rule (no site, no database)."""

import unittest

from spl_crm.campaign_matching import tokenizer as tk
from spl_crm.campaign_matching import brackets, contacts, rules
from spl_crm.campaign_matching.query import AND_RELATION, OR_RELATION, combine, qualifies

LEAD, CUSTOMER, QUOTATION, OPPORTUNITY, ENQUIRY, ADDRESS = 1, 2, 4, 8, 16, 32


class TokenizerTests(unittest.TestCase):
	def test_exact_whole_words(self):
		w = tk.index_words("Canon Mega Tank; CANNON-X printers (canon-inc.)")
		self.assertIn("canon", w)
		self.assertIn("cannon", w)
		self.assertIn("inc", w)
		self.assertNotIn("can", w)
		self.assertNotIn("canon-inc", w)

	def test_canon_is_not_cannon_or_can(self):
		self.assertIsNone(tk.field_hit("Cannon printers", ("canon",)))
		self.assertIsNone(tk.field_hit("Canonical ink", ("canon",)))
		self.assertIsNone(tk.field_hit("Canon printers", ("can",)))
		self.assertIsNotNone(tk.field_hit("CANON printers", ("canon",)))
		self.assertIsNotNone(tk.field_hit("B6 - LFP Canon Printer Sellers", ("canon",)))
		self.assertIsNotNone(tk.field_hit("Canon-Inc.", ("canon",)))

	def test_phrase_needs_adjacent_words_in_order(self):
		self.assertIsNotNone(tk.field_hit("Shop 4, Navi   Mumbai 400703", ("navi", "mumbai")))
		self.assertIsNone(tk.field_hit("Mumbai, Navi", ("navi", "mumbai")))
		self.assertIsNone(tk.field_hit("Navi city, Mumbai", ("navi", "mumbai")))

	def test_html_and_entities(self):
		self.assertIn("canon", tk.index_words("<p>Canon&nbsp;<b>iPF</b> &amp; Epson</p>"))
		self.assertNotIn("p", tk.index_words("<p>Canon</p>"))
		self.assertIn("epson", tk.index_words("Canon &amp; Epson"))

	def test_email_and_phone_extras(self):
		w = tk.index_words("Mail A.B@Example.com", phone=False)
		self.assertIn("a.b@example.com", w)
		self.assertIn("example", w)
		p = tk.index_words("+91 98765-43210, 0141 2345678", phone=True)
		self.assertIn("9876543210", p)
		self.assertIn("919876543210", p)
		self.assertIn("1412345678", p)

	def test_parse_keywords(self):
		kws = tk.parse_keywords(" Canon, jaipur ,, Navi Mumbai,canon,\n  98765 43210 ")
		self.assertEqual([k.words for k in kws], [("canon",), ("jaipur",), ("navi", "mumbai"), ("9876543210",)])
		self.assertEqual(tk.parse_keywords(None), [])
		self.assertEqual(tk.parse_keywords(" , ,"), [])
		with self.assertRaises(tk.KeywordError):
			tk.parse_keywords("canon, ---")
		with self.assertRaises(tk.KeywordError):
			tk.parse_keywords(",".join(f"k{i}" for i in range(51)))
		with self.assertRaises(tk.KeywordError):
			tk.parse_keywords("x" * 101)

	def test_query_budget(self):
		with self.assertRaises(tk.KeywordError):
			tk.check_query([], [])
		many = tk.parse_keywords(",".join(f"a{i} b{i}" for i in range(21)))
		with self.assertRaises(tk.KeywordError):
			tk.check_query(many, [])

	def test_ascii_fast_path_equals_general_path(self):
		for text in ("Canon-Inc. #12 (Jaipur) a_b c.d", "<b>X1</b> &amp; Y2/Z3", "UPPER lower 007 e-mail@x.in", "  "):
			general = {w for w, _, _ in tk.spans(tk.display_text(text)) if len(w) <= tk.MAX_WORD} | tk.extra_words(text)
			self.assertEqual(tk.index_words(text), general, text)

	def test_unicode_and_case(self):
		self.assertIn("जयपुर", tk.index_words("जयपुर, राजस्थान"))
		self.assertEqual(tk.sequence("ÉCOLE École"), ["école", "école"])


class PatternTests(unittest.TestCase):
	"""word_pattern() is a MariaDB (PCRE) pattern; Python's re gives the same answers for these constructs."""

	@staticmethod
	def rx(words):
		import re

		p = tk.word_pattern(words).replace("[^[:alnum:]]", "[\\W_]").replace("[[:alnum:]]", "[^\\W_]")  # POSIX classes -> Python
		return re.compile(p, re.I)

	def test_whole_word_only(self):
		r = self.rx(("canon",))
		for ok in ("Canon", "B6 - LFP Canon Printer", "canon-inc", "x,canon.", "(CANON)", "canon_x"):
			self.assertTrue(r.search(ok), ok)
		for no in ("Cannon", "canonical", "uncanon", "cano", "can", "scanon"):
			self.assertFalse(r.search(no), no)

	def test_phrase_words_adjacent(self):
		r = self.rx(("navi", "mumbai"))
		self.assertTrue(r.search("Shop 4, Navi   Mumbai 400703"))
		self.assertTrue(r.search("navi-mumbai"))
		self.assertFalse(r.search("Mumbai, Navi"))
		self.assertFalse(r.search("navi city mumbai"))

	def test_phone_digits_with_separators(self):
		r = self.rx(("9876543210",))
		for ok in ("98765 43210", "98765-43210", "9876543210", "+91 98765 43210"):
			self.assertTrue(r.search(ok), ok)
		self.assertFalse(r.search("19876543210x1"[:3] + "98765432"))

	def test_special_characters_are_escaped(self):
		r = self.rx(("a@b.com",))
		self.assertTrue(r.search("mail a@b.com now"))
		self.assertFalse(r.search("aXb.com"))


class CombineTests(unittest.TestCase):
	STATES = {
		("Lead", "P1"): ({0, 1, 2}, LEAD | ADDRESS),
		("Lead", "P2"): ({0}, LEAD),
		("Customer", "P3"): ({0, 1}, CUSTOMER),
		("Lead", "P4"): ({2}, LEAD),
	}

	def test_and_requires_all(self):
		got = [p for p, _h, _m in combine(self.STATES, 2, 3)]
		self.assertEqual(got, [("Lead", "P1"), ("Customer", "P3")])

	def test_or_is_optional_and_ranks(self):
		got = combine(self.STATES, 2, 3)
		self.assertEqual(got[0][0], ("Lead", "P1"))  # has the optional keyword too

	def test_only_or_needs_one(self):
		got = {p for p, _h, _m in combine(self.STATES, 0, 3)}
		self.assertEqual(len(got), 4)

	def _who(self, relation, n_and=2, n_total=3):
		return {p[1] for p, _h, _m in combine(self.STATES, n_and, n_total, relation)}

	def test_default_relation_is_the_old_behaviour(self):
		self.assertEqual(combine(self.STATES, 2, 3), combine(self.STATES, 2, 3, OR_RELATION))
		self.assertEqual(self._who(OR_RELATION), {"P1", "P3"})

	def test_and_relation_needs_all_and_plus_one_or(self):
		self.assertEqual(self._who(AND_RELATION), {"P1"})  # P3 has the AND words but no OR word

	def test_india_cannon_6505(self):
		# keywords: 0 india (AND box), 1 cannon, 2 6505 (OR box)
		parties = {("L", "a"): ({0}, 1), ("L", "b"): ({0, 1}, 1), ("L", "c"): ({0, 2}, 1), ("L", "d"): ({1, 2}, 1)}
		got = lambda rel: {p[1] for p, _h, _m in combine(parties, 1, 3, rel)}
		self.assertEqual(got(OR_RELATION), {"a", "b", "c"})  # india | india,cannon | india,6505
		self.assertEqual(got(AND_RELATION), {"b", "c"})  # india,cannon | india,6505

	def test_one_box_only_is_the_same_for_both(self):
		for rel in (OR_RELATION, AND_RELATION):
			self.assertEqual(self._who(rel, 0, 3), {"P1", "P2", "P3", "P4"})  # only OR words
			self.assertEqual(self._who(rel, 2, 2), {"P1", "P3"})  # only AND words

	def test_unknown_relation_acts_as_or(self):
		self.assertEqual(qualifies({0, 1}, 2, 3, "whatever"), qualifies({0, 1}, 2, 3, OR_RELATION))

	def test_nothing_found(self):
		self.assertEqual(combine({}, 1, 1), [])
		self.assertEqual(combine({("Lead", "X"): (set(), 0)}, 0, 1), [])


class StatusRuleTests(unittest.TestCase):
	def test_anyone_can_open_and_close(self):
		self.assertEqual(rules.can_change("Draft", "Locked", False), (True, ""))
		self.assertEqual(rules.can_change("Locked", "Closed", False), (True, ""))
		self.assertTrue(rules.can_change("Locked", "Locked", False)[0])

	def test_only_system_manager_goes_back(self):
		for old, new in (("Locked", "Draft"), ("Closed", "Locked"), ("Closed", "Draft"), ("Draft", "Closed")):
			self.assertFalse(rules.can_change(old, new, False)[0], (old, new))
			self.assertTrue(rules.can_change(old, new, True)[0], (old, new))

	def test_unknown_status(self):
		self.assertFalse(rules.can_change("Draft", "Done", True)[0])


class LockTests(unittest.TestCase):
	RANKED = [(("Customer", "C1"), {0}, 1), (("Lead", "L2"), {0}, 1), (("Lead", "L3"), {0, 1}, 1)]

	def test_locked_parties_are_dropped(self):
		kept, skipped = rules.drop_locked(self.RANKED, {("Lead", "L2"), ("Lead", "L9")})
		self.assertEqual([r[0] for r in kept], [("Customer", "C1"), ("Lead", "L3")])
		self.assertEqual(skipped, 1)

	def test_nothing_locked_keeps_everyone(self):
		self.assertEqual(rules.drop_locked(self.RANKED, set()), (self.RANKED, 0))
		self.assertEqual(rules.drop_locked(self.RANKED, None), (self.RANKED, 0))

	def test_same_party_type_matters(self):
		kept, skipped = rules.drop_locked(self.RANKED, {("Customer", "L2")})
		self.assertEqual(skipped, 0)


class ContactPickTests(unittest.TestCase):
	def test_first_good_value_wins_in_priority_order(self):
		got = contacts.pick(["", None, "Not an email", " Sales@Canon.IN "], ["n/a", "98765 43210", "9123456780"], ["", "99999 88888"])
		self.assertEqual(got, {"email": "sales@canon.in", "mobile_no": "98765 43210", "whatsapp_no": "99999 88888"})

	def test_empty_when_nothing_usable(self):
		self.assertEqual(contacts.pick([None], ["", "12"], []), {"email": "", "mobile_no": "", "whatsapp_no": ""})

	ALL = {"email": "a@b.in", "mobile_no": "98765 43210", "whatsapp_no": "99999 88888"}

	def test_whatsapp_campaign_keeps_both_numbers_and_no_email(self):
		out, missing = contacts.for_channel(self.ALL, "WhatsApp")
		self.assertEqual(out, {"email": "", "mobile_no": "98765 43210", "whatsapp_no": "99999 88888"})
		self.assertFalse(missing)

	def test_email_campaign_keeps_only_email(self):
		out, missing = contacts.for_channel(self.ALL, "Email")
		self.assertEqual(out, {"email": "a@b.in", "mobile_no": "", "whatsapp_no": ""})
		self.assertFalse(missing)

	def test_party_without_the_needed_contact_is_flagged_not_dropped(self):
		self.assertTrue(contacts.for_channel({"email": "", "mobile_no": "98765 43210", "whatsapp_no": ""}, "Email")[1])
		self.assertTrue(contacts.for_channel({"email": "a@b.in", "mobile_no": "", "whatsapp_no": ""}, "WhatsApp")[1])
		self.assertFalse(contacts.for_channel({"email": "", "mobile_no": "", "whatsapp_no": "99999 88888"}, "WhatsApp")[1])

	def test_whatsapp_is_never_guessed_from_mobile(self):
		self.assertEqual(contacts.pick([], ["98765 43210"], [])["whatsapp_no"], "")


if __name__ == "__main__":
	unittest.main()


class PartyTypeGateTests(unittest.TestCase):
	LEAD, CUSTOMER, QUOTATION, OPPORTUNITY, ENQUIRY = 1, 2, 4, 8, 16

	def _ranked(self):
		return [(("Lead", "L1"), {}, 1), (("Customer", "C1"), {}, 2), (("Enquiry", "E1"), {}, 16)]

	def test_allowed_types(self):
		self.assertEqual(rules.allowed_party_types(self.ENQUIRY), {"Enquiry"})
		self.assertEqual(rules.allowed_party_types(self.LEAD | self.QUOTATION), {"Lead"})
		self.assertEqual(rules.allowed_party_types(self.LEAD | self.CUSTOMER), {"Lead", "Customer"})

	def test_only_enquiry_keeps_only_enquiries(self):
		kept, out = rules.gate_party_types(self._ranked(), self.ENQUIRY)
		self.assertEqual([r[0][0] for r in kept], ["Enquiry"])
		self.assertEqual(out, 2)

	def test_customer_unticked_drops_converted(self):
		kept, out = rules.gate_party_types(self._ranked(), self.LEAD | self.QUOTATION | self.OPPORTUNITY)
		self.assertEqual([r[0][0] for r in kept], ["Lead"])
		self.assertEqual(out, 2)

	def test_lead_and_customer_keep_both(self):
		kept, out = rules.gate_party_types(self._ranked(), self.LEAD | self.CUSTOMER)
		self.assertEqual({r[0][0] for r in kept}, {"Lead", "Customer"})

	def test_scan_mask_reads_linked_enquiries(self):
		self.assertTrue(rules.scan_mask(self.LEAD) & self.ENQUIRY)
		self.assertTrue(rules.scan_mask(self.CUSTOMER) & self.ENQUIRY)
		self.assertEqual(rules.scan_mask(self.ENQUIRY), self.ENQUIRY)


class WildcardTests(unittest.TestCase):
	def hit(self, keyword, text):
		words = tk.parse_keywords(keyword)[0].words
		found = bool(tk.field_hit(text, words))
		if found:  # the database pattern must not be stricter than the word check
			pattern = tk.word_pattern(words).replace("[^[:alnum:]]", r"[\W_]").replace("[[:alnum:]]", r"[^\W_]")
			self.assertRegex(text.lower(), pattern)
		return found

	def test_starts_with(self):
		self.assertTrue(self.hit("pri%", "Flex Printer"))
		self.assertTrue(self.hit("PRI%", "pri"))
		self.assertFalse(self.hit("pri%", "Supriya April"))

	def test_has_anywhere(self):
		for text in ("printer", "April", "Supriya"):
			self.assertTrue(self.hit("%pri%", text), text)
		self.assertFalse(self.hit("%pri%", "canon"))

	def test_phrase(self):
		self.assertTrue(self.hit("print% ink sell%", "Printer Ink Seller"))
		self.assertTrue(self.hit("%rint% ink", "Printing ink"))
		self.assertFalse(self.hit("print% ink", "Printer and Ink"))

	def test_rules(self):
		for bad in ("pr%", "%ab%", "%pri", "%"):
			with self.assertRaises(tk.KeywordError, msg=bad):
				tk.parse_keywords(bad)
		self.assertEqual(tk.parse_keywords("100% cotton")[0].words, ("100", "cotton"))
		self.assertEqual(tk.parse_keywords("abc%def")[0].words, ("abc", "def"))

	def test_in_bracket_and_not(self):
		_a, _o, n, groups = brackets.parse_search("(pri%, canon), not xer%", "")
		self.assertEqual([k.words for k in n], [("xer%",)])
		self.assertEqual(groups, [(0, 1)])


class BracketTests(unittest.TestCase):
	def listed(self, and_text, or_text, has, relation=AND_RELATION):
		a, o, _n, groups = brackets.parse_search(and_text, or_text)
		words = [k.text.lower() for k in a + o]
		found = {words.index(w) for w in has}
		return qualifies(found, len(a), len(words), relation, groups)

	def test_one_of_bracket_plus_or_word(self):
		a, o = "(Madhya Pradesh, Uttar Pradesh, Maharashtra)", "xerox, canon"
		self.assertTrue(self.listed(a, o, ["uttar pradesh", "canon"]))
		self.assertTrue(self.listed(a, o, ["maharashtra", "canon"]))
		self.assertFalse(self.listed(a, o, ["maharashtra"]))
		self.assertFalse(self.listed(a, o, ["xerox"]))
		self.assertTrue(self.listed(a, o, ["maharashtra"], OR_RELATION))

	def test_bracket_and_required_word(self):
		a, o = "(something, other), ram", "copy"
		self.assertTrue(self.listed(a, o, ["something", "ram", "copy"]))
		self.assertTrue(self.listed(a, o, ["other", "ram", "copy"]))
		self.assertFalse(self.listed(a, o, ["something", "copy"]))

	def test_two_brackets(self):
		self.assertTrue(self.listed("(a, b), (c, d)", "", ["b", "c"]))
		self.assertFalse(self.listed("(a, b), (c, d)", "", ["a", "b"]))

	def test_without_brackets_same_as_before(self):
		for and_text, or_text in (("canon, jaipur, not india", "lead"), ('"not working", canon', "-x"), ("", "a, b")):
			*old, groups = brackets.parse_search(and_text, or_text)
			self.assertEqual(tuple(old), tk.parse_query(and_text, or_text))
			self.assertEqual(groups, [(i,) for i in range(len(old[0]))])

	def test_score_counts_a_bracket_once(self):
		self.assertEqual(brackets.score({0, 1, 2}, 2, [(0, 1)]), 2)

	def test_bad_brackets(self):
		for bad in ("(a, b", "a, b)", "((a), b)", "()", "(a) b", "a (b)", "(a, not b)", "not (a, b)"):
			with self.assertRaises(tk.KeywordError, msg=bad):
				brackets.parse_search(bad, "")
		with self.assertRaises(tk.KeywordError):
			brackets.parse_search("(a, b)", "a")


class NotKeywordTests(unittest.TestCase):
	def test_not_prefixes(self):
		a, o, n = tk.parse_query("canon, jaipur, not india", "NOT  Delhi, -mumbai, !pune, lead")
		self.assertEqual([k.text for k in a], ["canon", "jaipur"])
		self.assertEqual([k.text for k in o], ["lead"])
		self.assertEqual([k.words for k in n], [("india",), ("delhi",), ("mumbai",), ("pune",)])

	def test_not_phrase_and_quoted_phrase(self):
		a, o, n = tk.parse_query('"not working", canon', "not new delhi")
		self.assertEqual([k.words for k in a], [("not", "working"), ("canon",)])
		self.assertEqual([k.words for k in n], [("new", "delhi")])

	def test_plain_not_word_is_a_keyword(self):
		a, o, n = tk.parse_query("not", "")
		self.assertEqual([k.words for k in a], [("not",)])
		self.assertEqual(n, [])

	def test_only_not_is_rejected(self):
		with self.assertRaises(tk.KeywordError):
			tk.parse_query("not india", "")

	def test_wanted_and_not_clash(self):
		with self.assertRaises(tk.KeywordError):
			tk.parse_query("canon, india", "not India")

	def test_drop_excluded(self):
		ranked = [(("Lead", "L1"), {0}, 1), (("Customer", "C1"), {0}, 2)]
		kept, n = rules.drop_excluded(ranked, {("Customer", "C1")})
		self.assertEqual([r[0] for r in kept], [("Lead", "L1")])
		self.assertEqual(n, 1)
		self.assertEqual(rules.drop_excluded(ranked, set()), (ranked, 0))
