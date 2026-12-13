"""Pure rules for Campaign Maker: status changes and the "already picked" exclusion (no Frappe, tested offline).

Statuses: Draft -> Locked -> Closed.
  Draft -> Locked     anyone who can edit the document
  Locked -> Closed   anyone who can edit the document
  every other move (Locked -> Draft, Closed -> Locked, Closed -> Draft, Draft -> Closed)   System Manager only
A Locked Campaign Maker locks the parties it picked, for its own Campaign only, until it is Closed.
"""

DRAFT, OPEN, CLOSED = "Draft", "Locked", "Closed"
STATUSES = (DRAFT, OPEN, CLOSED)
ANYONE = {(DRAFT, OPEN), (OPEN, CLOSED)}


def can_change(old, new, is_manager):
	"""(allowed, reason). Same status is always fine."""
	if old == new:
		return True, ""
	if new not in STATUSES or old not in STATUSES:
		return False, "Unknown status."
	if (old, new) in ANYONE:
		return True, ""
	if is_manager:
		return True, ""
	return False, f"Only a System Manager can change a Campaign Maker from {old} to {new}."


def drop_locked(ranked, locked):
	"""Remove parties that are locked by another Locked Campaign Maker of the same campaign.

	ranked: [(party, hits, mask)] as returned by query.combine. locked: set of (party_type, party).
	Returns (kept, skipped_count).
	"""
	if not locked:
		return list(ranked), 0
	kept = [r for r in ranked if r[0] not in locked]
	return kept, len(ranked) - len(kept)


# --- who can be picked (column 1 of the form) -------------------------------------------------------------------------
# Same bits as sources.LEAD / CUSTOMER / ENQUIRY (kept here so this module needs no Frappe).
LEAD_BIT, CUSTOMER_BIT, ENQUIRY_BIT = 1, 2, 16
PARTY_BITS = {"Lead": LEAD_BIT, "Customer": CUSTOMER_BIT, "Enquiry": ENQUIRY_BIT}


def allowed_party_types(mask):
	"""The party types the ticks allow: Lead (never converted), Customer (incl. converted leads), Enquiry (no lead / customer)."""
	return {t for t, bit in PARTY_BITS.items() if mask & bit}


def scan_mask(mask):
	"""The module mask used to read records. A lead's / customer's own linked Enquiries are searched with it even when the
	Enquiry box is off; the Enquiry box itself only adds standalone enquiries (decided by allowed_party_types)."""
	return mask | (ENQUIRY_BIT if mask & (LEAD_BIT | CUSTOMER_BIT) else 0)


def gate_party_types(ranked, mask):
	"""Keep only parties whose type is ticked. ranked: [(party, hits, mask)]. Returns (kept, left_out_count)."""
	allowed = allowed_party_types(mask)
	kept = [r for r in ranked if r[0][0] in allowed]
	return kept, len(ranked) - len(kept)


def drop_excluded(ranked, banned):
	"""Remove parties that hit a NOT keyword. Returns (kept, removed_count)."""
	if not banned:
		return ranked, 0
	kept = [r for r in ranked if r[0] not in banned]
	return kept, len(ranked) - len(kept)
