"""Send Email Campaigns a few at a time and keep their totals. Decisions live in rules.py.

tick() runs every minute (hooks.scheduler_events). For every Scheduled / Running / Paused campaign it:
  1. starts a Scheduled one whose start time has come,
  2. copies the Email Queue outcome onto Queued recipients (Frappe sends and retries the queue itself),
  3. pauses on a run of failures or when the sending account can no longer send,
  4. inside the sending hours and under the account's daily limit, claims a batch of Pending rows (an atomic
     Pending -> Queued update, so a person is never sent twice even if two ticks overlap) and queues one email each
     through frappe.sendmail with the campaign as reference (unsubscribe link + header, see unsubscribe.py),
  5. marks the campaign Completed when nobody is Pending or Queued.
"""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate, now_datetime
from frappe.utils.jinja import validate_template

from spl_crm.email_campaign import CAMPAIGN, RECIPIENT, audience, rules, unsubscribe
from spl_crm.email_campaign.settings import get_settings

ERROR_LEN = 140


def _commit():
	if not frappe.flags.get("spl_email_no_commit"):
		frappe.db.commit()  # nosemgrep: scheduler job, commit per batch


def tick():
	if not frappe.db.exists("DocType", CAMPAIGN):
		return
	names = frappe.get_all(CAMPAIGN, filters={"status": ["in", [rules.SCHEDULED, rules.RUNNING, rules.PAUSED]]}, pluck="name")
	if not names:
		return
	s = get_settings()
	for name in names:
		try:
			run_campaign(name, s)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"spl_crm: email campaign {name} tick failed")
		_commit()
	arm_timer()


# ---- exact start for scheduled campaigns -------------------------------------------------------------------------
# Frappe's scheduler checks only every few minutes and RQ's own timer is switched off by Frappe, so a campaign
# scheduled for 12:18:22 would start at the next check (up to 4 min late). Each check (and each Approve) arms ONE
# timer job that covers everything due before the next check: it re-reads the campaigns every few seconds and starts
# each one at its exact second. It exits when nothing is due inside its window.

TIMER_JOB = "spl_email_campaign_timer"
TIMER_MARGIN = 30  # seconds past the next scheduler check, so windows overlap
TIMER_STEP = 5  # longest sleep between re-reads, seconds


def timer_window():
	from frappe.utils.scheduler import get_scheduler_tick

	return get_scheduler_tick() + TIMER_MARGIN


def _due_before(until):
	return frappe.get_all(CAMPAIGN, filters={"status": rules.SCHEDULED, "send_mode": "Later", "start_at": ["<=", until]},
		fields=["name", "start_at"], order_by="start_at asc")


def arm_timer():
	"""Start the timer job if a scheduled campaign is due before the next scheduler check (no-op otherwise)."""
	from frappe.utils import add_to_date

	window = timer_window()
	if not _due_before(add_to_date(now_datetime(), seconds=window)):
		return
	frappe.enqueue("spl_crm.email_campaign.engine.timer", queue="long", timeout=6 * 3600,
		job_id=TIMER_JOB, deduplicate=True, enqueue_after_commit=True)


def timer():
	import time

	from frappe.utils import add_to_date

	failed = set()  # a start that raised is left to the next scheduler check (no tight retry loop)
	while True:
		frappe.db.rollback()  # fresh view: campaigns approved, rescheduled or cancelled meanwhile
		now = now_datetime()
		# rolling window, so a campaign approved while this job runs is still covered
		upcoming = [c for c in _due_before(add_to_date(now, seconds=timer_window())) if c.name not in failed]
		if not upcoming:
			return
		for c in upcoming:
			if get_datetime(c.start_at) <= now:
				try:
					run_campaign(c.name)
				except Exception:
					frappe.db.rollback()
					failed.add(c.name)
					frappe.log_error(title=f"spl_crm: email campaign {c.name} timed start failed")
				_commit()
		later = [get_datetime(c.start_at) for c in upcoming if get_datetime(c.start_at) > now]
		wait = (later[0] - now_datetime()).total_seconds() if later else TIMER_STEP
		time.sleep(rules.timer_sleep(wait, TIMER_STEP))


def run_campaign(name, s=None, now=None):
	s = s or get_settings()
	now = now or now_datetime()
	doc = frappe.get_doc(CAMPAIGN, name)

	sync_outcomes(name)
	if doc.status == rules.SCHEDULED:
		if doc.send_mode == "Later" and doc.start_at and get_datetime(doc.start_at) > now:
			audience.refresh_totals(name)
			return
		set_status(doc, rules.RUNNING, started_on=doc.started_on or now)

	if doc.status == rules.RUNNING:
		why = account_problem(doc.email_account)
		if why:
			set_status(doc, rules.PAUSED, pause_reason=why)
		elif rules.should_pause(recent_outcomes(name, s.failure_streak), s.failure_streak):
			set_status(doc, rules.PAUSED, pause_reason=_("Paused by itself: the last {0} emails all failed. Check the Email Account and the Email Queue, then Resume.").format(s.failure_streak))
		elif doc.send_mode == "Now":
			# Now: everything at once (no speed, no sending hours); the daily limit still caps it
			n = rules.send_now_size(sent_today(doc.email_account, now), doc.daily_limit)
			if n and send_batch(doc, n, s):
				_deliver_now(name)
		elif rules.in_hours(now.hour, s.hours_start, s.hours_end):
			n = rules.batch_size(doc.speed_per_minute, sent_today(doc.email_account, now), doc.daily_limit)
			if n and send_batch(doc, n, s):
				_deliver_now(name)

	before = frappe.db.get_value(CAMPAIGN, name, ["c_sent", "c_failed", "c_queued"])
	t = audience.refresh_totals(name)
	if before != frappe.db.get_value(CAMPAIGN, name, ["c_sent", "c_failed", "c_queued"]):
		notify(name)
	if doc.status == rules.RUNNING and rules.is_finished(t):
		set_status(doc, rules.COMPLETED, finished_on=now_datetime())


def send_now(name):
	"""Background job started by Approve on a "Now" campaign: queue every email at once, then deliver this campaign's
	queue straight away over one SMTP connection (Frappe's own sender runs only every few minutes and skips mail
	queued in the last 10 seconds). Leftovers (failures to retry, daily limit) are handled by the normal tick."""
	doc = frappe.get_doc(CAMPAIGN, name)
	if doc.send_mode != "Now" or doc.status not in (rules.SCHEDULED, rules.RUNNING):
		return
	run_campaign(name)
	_commit()
	deliver_queue(name)
	run_campaign(name)  # record what was delivered; Completed when nothing is left
	_commit()


def _deliver_now(name):
	"""Send the batch just queued instead of waiting for Frappe's mail sender (every few minutes), then record results."""
	_commit()
	deliver_queue(name)
	sync_outcomes(name)


def deliver_queue(name):
	queues = frappe.get_all("Email Queue", filters={"reference_doctype": CAMPAIGN, "reference_name": name, "status": "Not Sent"}, pluck="name", order_by="creation asc")
	if not queues:
		return 0
	smtp = None
	done = 0
	for q in queues:
		try:
			eq = frappe.get_doc("Email Queue", q, for_update=True)
			if eq.status != "Not Sent":
				continue
			if smtp is None and eq.email_account:
				smtp = frappe.get_doc("Email Account", eq.email_account).get_smtp_server()
			eq.send(smtp_server_instance=smtp)
			done += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"spl_crm: email campaign {name} send-now delivery failed")
		_commit()
	return done


def set_status(doc, status, **values):
	values["status"] = status
	frappe.db.set_value(CAMPAIGN, doc.name, values)
	doc.update(values)
	notify(doc.name)


def notify(name):
	"""Tell open list and form pages that the campaign changed (db.set_value alone does not), so they refresh."""
	data = {"doctype": CAMPAIGN, "name": name, "user": frappe.session.user}
	frappe.publish_realtime("list_update", data, after_commit=True)
	frappe.publish_realtime("doc_update", {"doctype": CAMPAIGN, "name": name, "modified": frappe.db.get_value(CAMPAIGN, name, "modified")},
		doctype=CAMPAIGN, docname=name, after_commit=True)


def account_problem(account):
	"""A reason the Email Account cannot send, or None."""
	if not account:
		return _("No sending Email Account is set.")
	acc = frappe.db.get_value("Email Account", account, ["enable_outgoing", "email_id", "awaiting_password"], as_dict=True)
	if not acc:
		return _("Email Account {0} no longer exists.").format(account)
	if not acc.enable_outgoing:
		return _("Email Account {0} has outgoing email switched off.").format(account)
	if acc.awaiting_password:
		return _("Email Account {0} is waiting for its password.").format(account)
	clash = frappe.get_all("Email Account", filters={"email_id": acc.email_id, "enable_outgoing": 1, "name": ["!=", account]}, pluck="name")
	if clash:
		return _("Another sending Email Account ({0}) has the same address {1}; Frappe could send through it instead.").format(", ".join(clash), acc.email_id)
	return None


def account_notes(account):
	"""Warnings about the sending account that do not stop sending."""
	notes = []
	bcc = account and frappe.db.get_value("Email Account", account, "always_bcc")
	if bcc:
		notes.append(_("Email Account {0} has Always BCC set to {1}: every campaign email is also copied there. Clear it on the account if that is not wanted.").format(account, bcc))
	return notes


def sent_today(account, now=None):
	"""Campaign emails handed to this account since midnight (any campaign)."""
	day = getdate(now or now_datetime())
	return cint(frappe.db.sql(
		f"""select count(*) from `tab{RECIPIENT}` r join `tab{CAMPAIGN}` c on c.name = r.campaign
		where c.email_account = %s and r.queued_on >= %s and r.status in (%s, %s, %s)""",
		(account, day, rules.R_QUEUED, rules.R_SENT, rules.R_FAILED),
	)[0][0])


def recent_outcomes(campaign, streak):
	"""Newest first: "ok", "fail" or None for the last few emails this campaign handed to the queue."""
	rows = frappe.db.sql(
		f"""select r.status, q.status from `tab{RECIPIENT}` r left join `tabEmail Queue` q on q.name = r.email_queue
		where r.campaign = %s and r.status in (%s, %s, %s) order by r.queued_on desc limit %s""",
		(campaign, rules.R_QUEUED, rules.R_SENT, rules.R_FAILED, cint(streak) * 2),
	)
	out = []
	for rstatus, qstatus in rows:
		if rstatus == rules.R_SENT or qstatus in ("Sent", "Partially Sent"):
			out.append("ok")
		elif rstatus == rules.R_FAILED or qstatus in ("Error", "Expired", "Cancelled"):
			out.append("fail")
		else:
			out.append(None)
	return out


def sync_outcomes(campaign):
	"""Queued rows whose Email Queue row has a final outcome -> Sent / Failed."""
	limit = cint(frappe.db.get_system_setting("email_retry_limit")) or 3
	rows = frappe.db.sql(
		f"""select r.name, q.status, q.retry, q.modified, q.error from `tab{RECIPIENT}` r join `tabEmail Queue` q on q.name = r.email_queue
		where r.campaign = %s and r.status = %s and q.status not in ('Not Sent', 'Sending')""",
		(campaign, rules.R_QUEUED),
		as_dict=True,
	)
	for r in rows:
		outcome = rules.queue_outcome(r.status, r.retry, limit)
		if outcome == rules.R_SENT:
			frappe.db.set_value(RECIPIENT, r.name, {"status": rules.R_SENT, "sent_on": r.modified, "reason": ""}, update_modified=False)
		elif outcome == rules.R_FAILED:
			reason = _last_line(r.error) or f"Email Queue: {r.status}"
			frappe.db.set_value(RECIPIENT, r.name, {"status": rules.R_FAILED, "reason": reason[:ERROR_LEN]}, update_modified=False)


def _last_line(text):
	lines = [ln.strip() for ln in (text or "").replace("\\n", "\n").splitlines() if ln.strip()]
	return lines[-1] if lines else ""


def _claim(row_name):
	"""Pending -> Queued for one row; True only for the caller that changed it."""
	frappe.db.sql(
		f"update `tab{RECIPIENT}` set status = %s, queued_on = %s where name = %s and status = %s",
		(rules.R_QUEUED, now_datetime(), row_name, rules.R_PENDING),
	)
	return frappe.db._cursor.rowcount == 1


def send_batch(doc, n, s):
	rows = frappe.db.sql(
		f"select name, party_type, party, party_name, email from `tab{RECIPIENT}` where campaign = %s and status = %s order by idx limit %s",
		(doc.name, rules.R_PENDING, n),
		as_dict=True,
	)
	if not rows:
		return 0
	unsub = audience.unsubscribed_among(r.email for r in rows)
	mail = mail_parts(doc, s)
	sent = 0
	for r in rows:
		status, reason = rules.send_decision(r.email, unsub, s.test_mode, s.test_allowed)
		if status != rules.R_QUEUED:
			frappe.db.set_value(RECIPIENT, r.name, {"status": status, "reason": reason[:ERROR_LEN]}, update_modified=False)
			continue
		if not _claim(r.name):
			continue
		try:
			q = send_one(doc, r, mail)
		except Exception as e:
			frappe.db.set_value(RECIPIENT, r.name, {"status": rules.R_FAILED, "reason": (str(e) or type(e).__name__)[:ERROR_LEN]}, update_modified=False)
			frappe.log_error(title=f"spl_crm: email campaign {doc.name} send failed")
			continue
		if q:
			frappe.db.set_value(RECIPIENT, r.name, "email_queue", q.name, update_modified=False)
			sent += 1
		else:  # Frappe dropped the address (unsubscribed from this campaign)
			frappe.db.set_value(RECIPIENT, r.name, {"status": rules.R_UNSUBSCRIBED, "reason": "Unsubscribed"}, update_modified=False)
	return sent


# ---- building one email ------------------------------------------------------------------------------------------------


def mail_parts(doc, s=None):
	"""What is the same for every email of the campaign."""
	s = s or get_settings()
	email_id = frappe.db.get_value("Email Account", doc.email_account, "email_id")
	sender = frappe.utils.formataddr((doc.sender_name, email_id)) if doc.sender_name else email_id
	attachments = [{"file_url": a.file} for a in (doc.get("attachments") or []) if a.file]
	footer = f'<div style="margin-top:24px;color:#888;font-size:12px">{s.footer}</div>' if s.footer else ""
	return frappe._dict(sender=sender, reply_to=doc.reply_to or None, attachments=attachments, footer=footer)


def context(doc, r):
	party = None
	if r.get("party_type") and r.get("party"):
		try:
			party = frappe.get_doc(r["party_type"], r["party"])
		except frappe.DoesNotExistError:
			frappe.clear_last_message()
	name = r.get("party_name") or (party and party.get("title")) or ""
	return {
		"party_name": name,
		"first_name": (name.split() or [""])[0],
		"email": r.get("email") or "",
		"party_type": r.get("party_type") or "",
		"party": r.get("party") or "",
		"campaign": doc.title,
		"doc": party,
	}


def render(doc, r, mail):
	ctx = context(doc, r)
	subject = frappe.render_template(doc.subject or "", ctx).strip()
	body = frappe.render_template(doc.message or "", ctx) + mail.footer
	return subject, body


def check_templates(doc):
	"""Throw a readable error when the subject or the email has a broken {{ }} / {% %}."""
	for label, text in ((_("Subject"), doc.subject), (_("Email"), doc.message)):
		try:
			validate_template(text or "")
		except Exception as e:
			frappe.clear_last_message()
			frappe.throw(_("{0}: the {{{{ }}}} placeholders are not written correctly ({1}).").format(label, e))


def send_one(doc, r, mail, subject_prefix="", now=False):
	"""Queue one email (now=True: also send it right after the commit, for test emails)."""
	subject, body = render(doc, r, mail)
	frappe.flags.spl_email_recipient = r["email"]  # read by unsubscribe.on_email_queue_insert for the header link
	try:
		return _sendmail(doc, r, mail, subject_prefix + subject, body, now)
	finally:
		frappe.flags.spl_email_recipient = None


def _sendmail(doc, r, mail, subject, body, now):
	return frappe.sendmail(
		recipients=[r["email"]],
		sender=mail.sender,
		reply_to=mail.reply_to,
		subject=subject,
		message=body,
		attachments=mail.attachments,
		reference_doctype=CAMPAIGN,
		reference_name=doc.name,
		add_unsubscribe_link=1,
		unsubscribe_method=unsubscribe.METHOD,
		unsubscribe_message=_("Unsubscribe from these emails"),
		delayed=not now,
	)
