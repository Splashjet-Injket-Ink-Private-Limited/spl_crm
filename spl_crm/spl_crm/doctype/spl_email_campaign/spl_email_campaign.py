# Copyright (c) 2026, Splashjet Ink and contributors
# For license information, please see license.txt

"""One email sent to the picked parties of a Locked, Email-type Campaign Maker.

Draft (write, preview, send a test) -> Pending Approval (Sales User) -> Scheduled (approved) -> Running (the tick sends,
spl_crm.email_campaign.engine) -> Completed. Paused / Cancelled on the way. The email can only change in Draft, and
Approve needs a test send of exactly the current email. Recipients are SPL Email Campaign Recipient rows (one per party),
written by spl_crm.email_campaign.audience when the campaign is made from a Campaign Maker.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime

from spl_crm.email_campaign import RECIPIENT, audience, engine, rules
from spl_crm.email_campaign.settings import get_settings


class SPLEmailCampaign(Document):
	def onload(self):
		s = get_settings()
		self.set_onload("email_info", {
			"test_mode": s.test_mode,
			"test_allowed": sorted(s.test_allowed),
			"require_approval": s.require_approval,
			"is_approver": rules.is_approver(frappe.get_roles(), frappe.session.user),
			"account_problem": engine.account_problem(self.email_account) if self.email_account else None,
			"account_notes": engine.account_notes(self.email_account),
			"not_ready": self.not_ready() if self.status in (rules.DRAFT, rules.PENDING) else [],
			"test_hint": rules.test_hint(self.tested_fingerprint, self.current_fingerprint()) if self.status in (rules.DRAFT, rules.PENDING) else None,
			"require_test": s.require_test,
			"hours": [s.hours_start, s.hours_end],
		})

	# ---- validation ------------------------------------------------------------------------------------------------

	def validate(self):
		before = None if self.is_new() else self.get_doc_before_save()
		if before and before.status != self.status and not self.flags.status_change_ok:
			frappe.throw(_("The status changes only through the buttons on the form."))
		if before and self.status != rules.DRAFT and not self.flags.status_change_ok:
			if self.current_fingerprint() != rules.fingerprint(before.as_dict(), [a.file for a in before.get("attachments") or []]):
				frappe.throw(_("The email can only be changed while the campaign is in Draft."))
		if self.speed_per_minute is not None and not (1 <= int(self.speed_per_minute or 0) <= rules.MAX_SPEED):
			frappe.throw(_("Emails per Minute must be between 1 and {0}.").format(rules.MAX_SPEED))
		if int(self.daily_limit or 0) < 1:
			frappe.throw(_("Daily Limit must be at least 1."))
		if self.reply_to and not rules.clean_email(self.reply_to):
			frappe.throw(_("Reply To is not a valid email address."))
		if self.email_account and not frappe.db.get_value("Email Account", self.email_account, "enable_outgoing"):
			frappe.throw(_("Email Account {0} cannot send: tick Enable Outgoing on it first.").format(self.email_account))
		if self.send_mode == "Later" and not self.start_at:
			frappe.throw(_("Set Start At, or choose Send: Now."))
		engine.check_templates(self)

	def on_trash(self):
		if self.status not in (rules.DRAFT, rules.CANCELLED, rules.COMPLETED):
			frappe.throw(_("Pause and Cancel the campaign before deleting it."))
		frappe.db.delete(RECIPIENT, {"campaign": self.name})

	# ---- helpers ---------------------------------------------------------------------------------------------------

	def current_fingerprint(self):
		return rules.fingerprint(self.as_dict(), [a.file for a in self.get("attachments") or []])

	def not_ready(self):
		return rules.ready_to_send(self.as_dict(), audience.pending_count(self.name), self.tested_fingerprint, self.current_fingerprint(), get_settings().require_test)

	def start_now_job(self):
		"""Send Now: start sending right after approval instead of waiting for the next scheduler tick."""
		if self.send_mode == "Now":
			frappe.enqueue("spl_crm.email_campaign.engine.send_now", queue="long", timeout=3600, name=self.name,
				job_id=f"spl_email_send_now::{self.name}", deduplicate=True, enqueue_after_commit=True)

	def _set(self, status=None, comment=None, **values):
		if status:
			values["status"] = status
		self.update(values)
		self.flags.status_change_ok = True
		try:
			self.save()
		finally:
			self.flags.status_change_ok = False
		if comment:
			self.add_comment("Info", comment)

	# ---- form actions ----------------------------------------------------------------------------------------------

	@frappe.whitelist()
	def preview(self):
		self.check_permission("read")
		r = audience.first_recipient(self.name) or {"email": frappe.session.user, "party_name": frappe.utils.get_fullname()}
		subject, html = engine.render(self, r, engine.mail_parts(self))
		return {"to": r.get("email"), "party_name": r.get("party_name"), "subject": subject, "html": html}

	@frappe.whitelist()
	def send_test(self, emails):
		self.check_permission("write")
		if self.status not in (rules.DRAFT, rules.PENDING):
			frappe.throw(_("Test emails are for campaigns in Draft or Pending Approval."))
		if not self.email_account:
			frappe.throw(_("Choose the sending Email Account first."))
		why = engine.account_problem(self.email_account)
		if why:
			frappe.throw(why)
		ok, bad = rules.parse_addresses(emails)
		if bad:
			frappe.throw(_("Not valid: {0}").format(", ".join(frappe.utils.escape_html(b) for b in bad)))
		if not ok:
			frappe.throw(_("Give at least one address."))
		if len(ok) > rules.MAX_TEST_ADDRESSES:
			frappe.throw(_("At most {0} test addresses.").format(rules.MAX_TEST_ADDRESSES))
		sample = audience.first_recipient(self.name) or {"party_name": frappe.utils.get_fullname()}
		mail = engine.mail_parts(self)
		queued = []
		for e in ok:
			q = engine.send_one(self, {**sample, "email": e}, mail, subject_prefix="[TEST] ", now=True)
			if q:
				queued.append(e)
		if not queued:
			frappe.throw(_("Nothing was sent: these addresses unsubscribed from campaign emails."))
		frappe.db.set_value(self.doctype, self.name, {
			"tested_fingerprint": self.current_fingerprint(),
			"last_test_on": now_datetime(),
			"last_test_to": ", ".join(queued),
		}, update_modified=False)
		return {"sent_to": queued, "sample": sample.get("party_name")}

	@frappe.whitelist()
	def send_state(self):
		"""Fresh facts for the Approve dialog (the form's copy can be old)."""
		self.check_permission("read")
		self.reload()
		s = get_settings()
		return {
			"test_mode": s.test_mode,
			"test_allowed": sorted(s.test_allowed),
			"test_hint": rules.test_hint(self.tested_fingerprint, self.current_fingerprint()),
			"not_ready": self.not_ready(),
			"pending": audience.pending_count(self.name),
			"hours": [s.hours_start, s.hours_end],
		}

	@frappe.whitelist()
	def act(self, action, reason=None, when=None, start_at=None):
		self.check_permission("write")
		# Work on the stored campaign, not the copy the browser sent: the sending job updates it every few seconds,
		# so the browser's copy is often a little old ("modified after you opened it"). The form saves edits first.
		self.reload()
		s = get_settings()
		approver = rules.is_approver(frappe.get_roles(), frappe.session.user)
		ok, result = rules.can_act(action, self.status, approver, s.require_approval)
		if not ok:
			frappe.throw(_(result), frappe.PermissionError if "Only" in result else frappe.ValidationError)
		user = frappe.session.user
		if action in ("submit", "approve"):
			why = self.not_ready()
			if action == "approve" and self.email_account:
				problem = engine.account_problem(self.email_account)
				why += [problem] if problem else []
			if why:
				frappe.throw("<br>".join(_(w) for w in why), title=_("Not ready yet"))
		timing = {}
		if action in ("submit", "approve") and when:
			try:
				mode, at = rules.when_to_send(when, get_datetime(start_at) if start_at else None, now_datetime())
			except ValueError as e:
				frappe.throw(_(str(e)), title=_("When to send"))
			timing = {"send_mode": mode, "start_at": at} if mode == "Later" else {"send_mode": mode}
		if action == "submit":
			self._set(result, _("Sent for approval."), submitted_by=user, rejected_reason=None, **timing)
		elif action == "withdraw":
			self._set(result, _("Taken back to Draft."))
		elif action == "reject":
			if not (reason or "").strip():
				frappe.throw(_("Say why it is rejected."))
			self._set(result, _("Rejected: {0}").format(reason), rejected_reason=reason, approved_by=None, approved_on=None)
		elif action == "approve":
			if (timing.get("send_mode") or self.send_mode) == "Later":
				msg = _("Approved; scheduled for {0}.").format(frappe.utils.format_datetime(timing.get("start_at") or self.start_at))
			else:
				msg = _("Approved; sending now.")
				# Send Now goes straight to Running (no "Scheduled" step to confuse anyone)
				result = rules.RUNNING
				timing["started_on"] = self.started_on or now_datetime()
			self._set(result, msg, approved_by=user, approved_on=now_datetime(), rejected_reason=None, pause_reason=None, **timing)
			self.start_now_job()
		elif action == "pause":
			self._set(result, _("Paused."), pause_reason=(reason or _("Paused by {0}").format(frappe.utils.get_fullname(user))))
		elif action == "resume":
			self._set(result, _("Resumed."), pause_reason=None)
			self.start_now_job()
		elif action == "cancel":
			self._set(result, _("Cancelled."))
		audience.refresh_totals(self.name)
		if self.status == rules.SCHEDULED:
			engine.arm_timer()  # starts at the exact time if that is before the next scheduler check
		return {"status": self.status}
