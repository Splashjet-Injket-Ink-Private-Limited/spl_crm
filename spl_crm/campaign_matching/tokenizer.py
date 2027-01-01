"""Exact whole-word tokenizer shared by the indexer and the search (pure Python, no Frappe, no database).

The same functions build the index and read the keywords, so a word is found exactly when it was indexed.

Rules (decided with Ayush):
  - case-insensitive (NFKC + casefold);
  - every character that is not a letter or digit splits words (space - . / , _ @ ...), so "Canon-Inc." has the words canon, inc;
  - exact words only: "can" is not "canon", "cannon" is not "canon". No stemming, no stop words, no fuzzy matching;
  - unless the keyword says so: pri% is any word that starts with pri, %pri% any word that has pri in it (3+ letters);
  - a keyword with several words is a phrase: the words must be next to each other, in order, in one field;
  - an e-mail address is also indexed as one word (the whole address), a phone number as its digits (and its last 10 digits).
"""

import html
import re
import unicodedata
from collections import namedtuple

MAX_WORD = 100  # longer "words" (hashes, tokens) are not indexed
MAX_KEYWORDS = 50
MAX_KEYWORD_CHARS = 100
MAX_QUERY_WORDS = 40  # all words of all keywords, phrases counted word by word

_TAG = re.compile(r"</?[A-Za-z!][^>]*>")
# letters and digits of any script, plus combining marks (Hindi vowel signs and halant, Thai, accents) so words stay whole
_WORD = re.compile(r"(?:[^\W_]|[\u0300-\u036f\u0900-\u0963\u0966-\u0dff\u0e00-\u0e7f\u200c\u200d])+")
_EMAIL = re.compile(r"[^\s@<>,;:'\"()\[\]]+@[^\s@<>,;:'\"()\[\]]+\.[^\s@<>,;:'\"()\[\]]+")
_PHONE_LIKE = re.compile(r"^[\d\s+\-().]{7,}$")

Keyword = namedtuple("Keyword", "text words")  # words: tuple of normalised words; len > 1 means phrase


class KeywordError(ValueError):
	"""A keyword the user typed cannot be used (message is safe to show)."""


def display_text(text):
	"""The text as a person reads it: tags removed, entities decoded. Offsets from spans() refer to this string."""
	if text is None:
		return ""
	s = str(text)
	if "<" in s:
		s = _TAG.sub(lambda m: " " * len(m.group()), s)
	if "&" in s:
		s = html.unescape(s)
	return s


def _norm(token):
	return unicodedata.normalize("NFKC", token).casefold()


def spans(text):
	"""[(word, start, end)] over display_text(text); word is normalised, start/end are offsets into that text."""
	out = []
	for m in _WORD.finditer(text):
		for w in _WORD.findall(_norm(m.group())):
			out.append((w, m.start(), m.end()))
	return out


def sequence(text):
	"""The ordered list of normalised words of a field (used for phrase checks)."""
	return [w for w, _, _ in spans(display_text(text))]


def _phone_words(text):
	out = set()
	for piece in re.split(r"[,;/|\n]+", text or ""):
		digits = re.sub(r"\D", "", piece)
		if 7 <= len(digits) <= 15:
			out.add(digits)
			if len(digits) > 10:
				out.add(digits[-10:])
	return out


def extra_words(text, phone=False):
	"""Whole-token words added on top of the plain words: complete e-mail addresses and phone digits."""
	text = display_text(text)
	out = set()
	if "@" in text:
		for m in _EMAIL.finditer(_norm(text)):
			addr = m.group().strip(".")
			if len(addr) <= MAX_WORD:
				out.add(addr)
	if phone and text:
		out |= _phone_words(text)
	return out


_ASCII_WORD = re.compile(r"[a-z0-9]+")


def index_words(text, phone=False):
	"""Every word to index for one field value: set of normalised words (plain words + e-mail / phone extras)."""
	if text is None or text == "":
		return set()
	shown = display_text(text)
	if shown.isascii():  # fast path, same result as the general path for ASCII text
		words = {w for w in _ASCII_WORD.findall(shown.lower()) if len(w) <= MAX_WORD}
	else:
		words = {w for w, _, _ in spans(shown) if len(w) <= MAX_WORD}
	return words | extra_words(shown, phone) if ("@" in shown or phone) else words


_NOT = re.compile(r"^(?:not\s+|[-!]\s*)(?=\S)", re.I)


def split_not(raw):
	"""Split a keyword field into (normal items, NOT items).

	An item starting with `not ` (any case), `-` or `!` is a NOT item: `canon, jaipur, not india`. An item in quotes is
	never a NOT item, so a real phrase like "not working" can still be searched. Returns two lists of text.
	"""
	plain, negated = [], []
	for item in re.split(r"[,\n\r]+", "" if raw is None else str(raw)):
		item = item.strip()
		if not item:
			continue
		if item[0] in "\"'\u201c\u2018":
			plain.append(item)
			continue
		m = _NOT.match(item)
		if m:
			negated.append(item[m.end():].strip())
		else:
			plain.append(item)
	return plain, negated


def parse_query(and_text, or_text):
	"""Parse both fields. Returns (and_keywords, or_keywords, not_keywords); NOT items from both fields are merged.

	Raises KeywordError when a word is both wanted and excluded, or nothing is wanted.
	"""
	and_plain, and_not = split_not(and_text)
	or_plain, or_not = split_not(or_text)
	and_kws = parse_keywords(",".join(and_plain))
	have = {k.words for k in and_kws}
	or_kws = [k for k in parse_keywords(",".join(or_plain)) if k.words not in have]
	not_kws = parse_keywords(",".join(and_not + or_not))
	clash = {k.words for k in and_kws + or_kws} & {k.words for k in not_kws}
	if clash:
		raise KeywordError("A keyword cannot be both wanted and NOT: " + ", ".join(" ".join(w) for w in sorted(clash)))
	check_query(and_kws, or_kws, not_kws)
	return and_kws, or_kws, not_kws


def parse_keywords(raw):
	"""Split a comma (or new-line) separated field into Keyword tuples. Empty items and duplicates are dropped.

	Raises KeywordError for a keyword with no letters or digits, a keyword that is too long or too many keywords.
	"""
	if raw is None:
		return []
	items = [s.strip() for s in re.split(r"[,\n\r]+", str(raw))]
	out, seen = [], set()
	for item in items:
		if not item:
			continue
		if len(item) > MAX_KEYWORD_CHARS:
			raise KeywordError(f"Keyword is too long (over {MAX_KEYWORD_CHARS} characters): {item[:30]}...")
		words = _keyword_words(item)
		if not words:
			raise KeywordError(f"Keyword has no letters or digits: {item}")
		if words in seen:
			continue
		seen.add(words)
		out.append(Keyword(item, words))
	if len(out) > MAX_KEYWORDS:
		raise KeywordError(f"Too many keywords ({len(out)}); the limit is {MAX_KEYWORDS}.")
	return out


# a word with a % stuck to it: pri%, %pri%. A % between two words (a%b) only separates them, as any punctuation does.
_MARKED = re.compile(rf"(?<!{_WORD.pattern[:-1]})(%*)({_WORD.pattern})(%*)(?!{_WORD.pattern[:-1]})")
MIN_WILDCARD = 3


def _marked_words(item, norm):
	"""The words of a keyword with its wildcards kept on them ("pri%", "%pri%"). A number like 100% stays a plain word."""
	out, pos = [], 0
	for m in _MARKED.finditer(norm):
		before, word, after = bool(m.group(1)), m.group(2), bool(m.group(3))
		if not (before or after) or (word.isdigit() and not before):
			continue
		if not after:
			raise KeywordError(f"Use {word}% (starts with) or %{word}% (has it anywhere), not {item}")
		if len(word) < MIN_WILDCARD:
			raise KeywordError(f"A word with % needs at least {MIN_WILDCARD} letters: {item}")
		out += [w for w in _WORD.findall(norm[pos : m.start()]) if len(w) <= MAX_WORD]
		out.append(("%" if before else "") + word + "%")
		pos = m.end()
	return tuple(out + [w for w in _WORD.findall(norm[pos:]) if len(w) <= MAX_WORD])


def _keyword_words(item):
	norm = _norm(item).strip()
	if _EMAIL.fullmatch(norm):
		return (norm,)
	if _PHONE_LIKE.match(norm):
		digits = re.sub(r"\D", "", norm)
		if 7 <= len(digits) <= 15:
			return ((digits[-10:] if len(digits) > 10 else digits),)
	return _marked_words(item, norm)


def word_matches(word, wanted):
	"""Is this word of a text the wanted keyword word (which may be pri% or %pri%)?"""
	if not wanted.endswith("%"):
		return word == wanted
	if wanted.startswith("%"):
		return wanted[1:-1] in word
	return word.startswith(wanted[:-1])


def check_query(and_keywords, or_keywords, not_keywords=()):
	"""Total word budget for one search (keeps the SQL join small)."""
	total = sum(len(k.words) for k in list(and_keywords) + list(or_keywords) + list(not_keywords))
	if total > MAX_QUERY_WORDS:
		raise KeywordError(f"Too many words in the keywords ({total}); the limit is {MAX_QUERY_WORDS}.")
	if not and_keywords and not or_keywords:
		raise KeywordError(
			"Enter at least one keyword to look for in AND or OR (NOT keywords only remove parties)."
			if not_keywords
			else "Enter at least one keyword in AND or OR."
		)


def find_phrase(seq, words):
	"""Index of the first place where `words` appear next to each other, in order, in `seq`; -1 if absent."""
	n = len(words)
	if n == 0 or n > len(seq):
		return -1
	for i in range(len(seq) - n + 1):
		if all(word_matches(seq[i + j], w) for j, w in enumerate(words)):
			return i
	return -1


def field_hits(text, wordsets, phone=False):
	"""Which keywords does this field value contain? `wordsets` is {key: tuple of words}.

	Returns {key: snippet} with the hit marked [[like this]]. One word: it is one of the field's words (or its whole
	e-mail / phone number). Several words: a phrase, adjacent and in order. Same rules as the index, so the evidence
	shown to the user is exactly what the search matched.
	"""
	shown = display_text(text)
	sp = spans(shown)
	seq = [w for w, _, _ in sp]
	pos = None
	extras = None
	out = {}
	for key, words in wordsets.items():
		n = len(words)
		if n == 1 and not words[0].endswith("%"):
			w = words[0]
			if pos is None:
				pos = {}
				for idx, ww in enumerate(seq):
					pos.setdefault(ww, idx)
			if w in pos:
				i = pos[w]
				out[key] = _snippet(shown, sp[i][1], sp[i][2])
				continue
			if extras is None:
				extras = extra_words(shown, phone)
			if w in extras:
				m = re.search(re.escape(w), shown, re.I)
				out[key] = _snippet(shown, m.start(), m.end()) if m else _snippet(shown, 0, 0)
		else:
			i = find_phrase(seq, words)
			if i >= 0:
				out[key] = _snippet(shown, sp[i][1], sp[i + n - 1][2])
	return out


def field_hit(text, words, phone=False):
	"""Snippet if the keyword (tuple of words) is in the field value, else None."""
	return field_hits(text, {0: tuple(words)}, phone).get(0)


def _snippet(shown, start, end, pad=40):
	a = max(0, start - pad)
	b = min(len(shown), end + pad)
	head = ("..." if a > 0 else "") + shown[a:start]
	tail = shown[end:b] + ("..." if b < len(shown) else "")
	hit = shown[start:end]
	text = f"{head}[[{hit}]]{tail}" if hit else shown[:2 * pad]
	return " ".join(text.split())


_REGEX_SPECIAL = re.compile(r"([\\.^$|?*+()\[\]{}\-@/#&!%~])")


def word_pattern(words):
	"""A MariaDB (PCRE) REGEXP for one keyword: its words as whole words, phrase words separated by any non-letter/digit.

	Case does not matter (the column collation is case-insensitive). The result is a safe superset of what the
	tokenizer accepts; the exact check is field_hits() on the rows that are shown.
	"""
	parts = []
	for i, w in enumerate(words):
		before, after, w = w.startswith("%"), w.endswith("%"), w.strip("%")
		if w.isdigit() and 7 <= len(w) <= 15 and not (before or after):  # a phone number: digits may be separated
			part = "[^[:alnum:]]*".join(w)
		else:
			part = _REGEX_SPECIAL.sub(r"\\\1", w)
		# a wildcard at an outer end needs nothing there; inside a phrase it must run to the end of its word
		if before and i:
			part = "[[:alnum:]]*" + part
		if after and i < len(words) - 1:
			part += "[[:alnum:]]*"
		parts.append(part)
	head = "" if words[0].startswith("%") else "(?<![[:alnum:]])"
	tail = "" if words[-1].endswith("%") else "(?![[:alnum:]])"
	return head + "[^[:alnum:]]+".join(parts) + tail
