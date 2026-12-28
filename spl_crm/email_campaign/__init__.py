"""Email Campaign: write one email and send it to the picked parties of a Locked Email-type Campaign Maker.

rules.py      pure decisions (no Frappe), tested offline
audience.py   the recipient Set (locked from a Campaign Maker) and the campaign rows made from it
engine.py     the scheduler tick that sends a few emails a minute and keeps the totals
unsubscribe.py  the unsubscribe link / one-click List-Unsubscribe header and its endpoint
"""

CAMPAIGN = "SPL Email Campaign"
RECIPIENT = "SPL Email Campaign Recipient"
SET = "SPL Email Recipient Set"
SET_MEMBER = "SPL Email Recipient Set Member"
SETTINGS = "SPL Email Settings"
