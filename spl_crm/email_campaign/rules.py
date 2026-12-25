"""Pure rules for Email Campaigns (no Frappe, tested offline: spl_crm.tests.test_email_campaign_offline).

Statuses
  Draft             being written; the only status in which the email can be changed
  Pending Approval  sent for approval by someone who may not approve
  Scheduled         approved; the tick starts it at Start At (or at once)
  Running           the tick is sending
  Paused            stopped by a person or by the tick (failures, account off); Resume puts it back to Scheduled
  Completed         everyone was handled (nothing Pending or Queued left)
  Cancelled         stopped for good; Pending people are never sent
"""

import hashlib
import re

DRAFT, PENDING, SCHEDULED, RUNNING, PAUSED, COMPLETED, CANCELLED = (
	"Draft", "Pending Approval", "Scheduled", "Running", "Paused", "Completed", "Cancelled",
)
STATUSES = (DRAFT, PENDING, SCHEDULED, RUNNING, PAUSED, COMPLETED, CANCELLED)
ACTIVE = (SCHEDULED, RUNNING)

# recipient statuses
R_PENDING, R_QUEUED, R_SENT, R_FAILED, R_SKIPPED, R_UNSUBSCRIBED = (
	"Pending", "Queued", "Sent", "Failed", "Skipped", "Unsubscribed",
)
R_STATUSES = (R_PENDING, R_QUEUED, R_SENT, R_FAILED, R_SKIPPED, R_UNSUBSCRIBED)

APPROVER_ROLES = ("System Manager", "Sales Manager")
EDITOR_ROLES = ("System Manager", "Sales Manager", "Sales User")

# action -> (allowed from, to, approver only)
ACTIONS = {
	"submit": ((DRAFT,), PENDING, False),
	"withdraw": ((PENDING,), DRAFT, False),
	"reject": ((PENDING,), DRAFT, True),
	"approve": ((DRAFT, PENDING), SCHEDULED, True),
	"pause": ((SCHEDULED, RUNNING), PAUSED, False),
	"resume": ((PAUSED,), SCHEDULED, True),
	"cancel": ((DRAFT, PENDING, SCHEDULED, RUNNING, PAUSED), CANCELLED, True),
}

# the fields that make up "the email": a test send is valid only for exactly these values
CONTENT_FIELDS = ("email_account", "sender_name", "reply_to", "subject", "message")

DEFAULT_SPEED = 20  # emails a minute
MAX_SPEED = 200
DEFAULT_DAILY_LIMIT = 300  # per sending account (Brevo's free plan allows 300 a day)
DEFAULT_FAILURE_STREAK = 10
DEFAULT_START_HOUR, DEFAULT_END_HOUR = 9, 21
MAX_TEST_ADDRESSES = 5

_EMAIL = re.compile(r"^[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[A-Za-z]{2,}$")


def is_approver(roles, user=None):
	return user == "Administrator" or any(r in APPROVER_ROLES for r in roles or ())


def can_act(action, status, approver, require_approval=True):
	"""(allowed, new status or reason). `approve` from Draft skips Pending Approval (approvers only)."""
	if action not in ACTIONS:
		return False, "Unknown action."
	sources, target, approver_only = ACTIONS[action]
	if status not in sources:
		return False, f"Not possible while the campaign is {status}."
	if approver_only and not approver:
		return False, "Only a Sales Manager or System Manager can do this."
	if action == "submit" and (approver or not require_approval):
		return False, "No approval needed: use Approve & Schedule."
	return True, target


def clean_email(value):
	"""The lower-cased address, or None when it is not a usable single address."""
	v = (value or "").strip().lower()
	return v if _EMAIL.match(v) else None


def parse_addresses(text):
	"""Comma / newline / semicolon separated addresses -> (valid [unique, in order], invalid [raw])."""
	ok, bad, seen = [], [], set()
	for raw in re.split(r"[,;\n]+", text or ""):
		raw = raw.strip()
		if not raw:
			continue
		e = clean_email(raw)
		if not e:
			bad.append(raw)
		elif e not in seen:
			seen.add(e)
			ok.append(e)
	return ok, bad


def plan_recipients(rows, unsubscribed=()):
	"""The recipient rows for a new campaign, from the picked Campaign Maker results (in list order).

	rows: [{"party_type", "party", "party_name", "email"}]. unsubscribed: lower-cased addresses that opted out.
	Returns [{..., "email", "status", "reason"}]: one row per picked party, so the totals add up to the picked count;
	only the first party with an address is Pending, the others are Skipped / Unsubscribed with the reason."""
	unsub = {e.lower() for e in unsubscribed or ()}
	seen = {}
	out = []
	for r in rows:
		email = clean_email(r.get("email"))
		row = {
			"party_type": r.get("party_type") or "",
			"party": r.get("party") or "",
			"party_name": (r.get("party_name") or "")[:140],
			"email": email or (r.get("email") or "").strip()[:140],
			"status": R_PENDING,
			"reason": "",
		}
		if not (r.get("email") or "").strip():
			row["status"], row["reason"] = R_SKIPPED, "No email address"
		elif not email:
			row["status"], row["reason"] = R_SKIPPED, "Not a valid email address"
		elif email in unsub:
			row["status"], row["reason"] = R_UNSUBSCRIBED, "Unsubscribed earlier"
		elif email in seen:
			row["status"], row["reason"] = R_SKIPPED, f"Same email as {seen[email]}"
		else:
			seen[email] = f"{row['party_type']} {row['party']}".strip()
		out.append(row)
	return out


def send_decision(email, unsubscribed, test_mode, allowed):
	"""Just before one email is sent: (status, reason). (R_QUEUED, "") means send it."""
	e = (email or "").lower()
	if e in unsubscribed:
		return R_UNSUBSCRIBED, "Unsubscribed"
	if test_mode and e not in allowed:
		return R_SKIPPED, "Test mode: address is not in the allowed test addresses"
	return R_QUEUED, ""


def in_hours(hour, start, end):
	"""Is `hour` (0-23) inside the sending window? start == end means any time; start > end wraps past midnight."""
	if start == end:
		return True
	if start < end:
		return start <= hour < end
	return hour >= start or hour < end


def batch_size(speed, sent_today, daily_limit):
	"""How many to send in this one-minute tick."""
	speed = max(1, min(int(speed or DEFAULT_SPEED), MAX_SPEED))
	left = int(daily_limit or DEFAULT_DAILY_LIMIT) - int(sent_today or 0)
	return max(0, min(speed, left))


def send_now_size(sent_today, daily_limit):
	"""How many a "Now" campaign may send in one go: whatever is left of today's limit."""
	return max(0, int(daily_limit or DEFAULT_DAILY_LIMIT) - int(sent_today or 0))


def timer_sleep(seconds_to_next, step):
	"""How long the exact-start timer sleeps: up to the next start time, but never longer than `step` (it re-reads
	the campaigns in between) and never a busy loop."""
	return max(0.2, min(float(step), float(seconds_to_next)))


def should_pause(outcomes, streak):
	"""outcomes: newest first, each "ok", "fail" or None (not known yet). True when the last `streak` known ones all failed."""
	streak = int(streak or DEFAULT_FAILURE_STREAK)
	known = [o for o in outcomes if o]
	return len(known) >= streak and all(o == "fail" for o in known[:streak])


def queue_outcome(queue_status, retry, retry_limit):
	"""An Email Queue row -> the recipient's final status, or None while it may still be sent (Frappe retries errors)."""
	if queue_status in ("Sent", "Partially Sent"):
		return R_SENT
	if queue_status in ("Expired", "Cancelled"):
		return R_FAILED
	if queue_status == "Error" and int(retry or 0) >= int(retry_limit or 3):
		return R_FAILED
	return None


def fingerprint(values, attachments=()):
	"""A short hash of the email as it would be sent; a test send records it and Approve requires it to still match."""
	h = hashlib.sha256()
	for f in CONTENT_FIELDS:
		h.update(f.encode())
		h.update(b"\0")
		h.update(str(values.get(f) or "").encode())
		h.update(b"\0")
	for a in attachments or ():
		h.update(str(a or "").encode())
		h.update(b"\0")
	return h.hexdigest()[:16]


def ready_to_send(values, recipients_pending, tested_fingerprint, current_fingerprint, require_test=True):
	"""Reasons the campaign cannot be approved yet ([] when it can). require_test=False drops the test-email rule."""
	why = []
	if not values.get("email_account"):
		why.append("Choose the sending Email Account.")
	if not (values.get("subject") or "").strip():
		why.append("Write a subject.")
	if not strip_tags(values.get("message") or "").strip():
		why.append("Write the email.")
	if not recipients_pending:
		why.append("Nobody is left to send to.")
	if not require_test:
		pass
	elif not tested_fingerprint:
		why.append("Send a test email first.")
	elif tested_fingerprint != current_fingerprint:
		why.append("The email changed after the last test: send a test again.")
	return why


def test_hint(tested_fingerprint, current_fingerprint):
	"""Suggestion state for the form: None (tested as it is), "never" (no test yet) or "changed" (edited since the test)."""
	if not tested_fingerprint:
		return "never"
	return None if tested_fingerprint == current_fingerprint else "changed"


def when_to_send(choice, start_at, now):
	"""Approve dialog choice -> (send_mode, start_at) or raises ValueError with a plain message.
	choice: "now" or "later"; start_at/now: datetimes (start_at may be None for "now")."""
	if choice == "now":
		return "Now", None
	if choice == "later":
		if not start_at:
			raise ValueError("Pick the date and time to send.")
		if start_at <= now:
			raise ValueError("The scheduled time is in the past: pick a later time, or choose Send Now.")
		return "Later", start_at
	raise ValueError("Choose Send Now or Schedule.")


def strip_tags(html):
	return re.sub(r"<[^>]+>", " ", html or "").replace("&nbsp;", " ")


def add_list_unsubscribe(raw, url):
	"""Put List-Unsubscribe + List-Unsubscribe-Post (RFC 8058 one-click) into a raw MIME message's top headers.

	Frappe's email_headers option prefixes "X-" to every name, which mail providers ignore, so the stored message is
	edited instead. Left unchanged when there is no header block, no URL, or the header is already there."""
	if not raw or not url:
		return raw
	nl = "\r\n" if "\r\n" in raw.split("\n", 1)[0] + "\n" else "\n"
	end = raw.find(nl + nl)
	if end < 0:
		return raw
	head = raw[:end]
	if re.search(r"(?im)^list-unsubscribe:", head):
		return raw
	lines = nl.join([f"List-Unsubscribe: <{url}>", "List-Unsubscribe-Post: List-Unsubscribe=One-Click"])
	return head + nl + lines + raw[end:]


def totals(counts):
	"""{status: n} -> every recipient status with 0 for the missing ones, plus total."""
	out = {s: int(counts.get(s, 0) or 0) for s in R_STATUSES}
	out["total"] = sum(out[s] for s in R_STATUSES)
	return out


def is_finished(t):
	return t["total"] > 0 and not t[R_PENDING] and not t[R_QUEUED]
