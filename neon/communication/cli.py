"""Typed-only local communication preview; never routes messages into the LLM."""

from math import ceil
from time import monotonic

from neon.communication.contracts import ConnectorError, canonical_email
from neon.communication.calendar import CalendarSession, calendar_zone, EVENT_LIMIT, WINDOW_DAYS
from neon.communication.media import MediaReader
from neon.communication.calendar_practice import (
    CalendarPractice, CalendarPracticeError, GUESTS, MAX_WEEKS, make_spec, occurrences,
)
from neon.communication.session import CommunicationSession
from neon.communication.drafts import (
    DraftError, DraftPractice, MAX_BODY_BYTES, MAX_BODY_LINES, PRACTICE_RECIPIENTS, SampleAttachment,
)
from neon.tools.execution import ToolExecutionCancelled

COMM_HELP = """\
/comm connect gmail   Authorize one Gmail metadata-only session in your browser
/comm status          Show the verified local account and remaining session time
/comm inbox           Read up to five inbox header sets after explicit approval
/comm disconnect      Discard local access (does not revoke Google authorization)
/comm revoke          Request Google OAuth revocation, then discard local access
/comm practice draft  Create a local synthetic email draft; no account access
/comm practice preview Show the exact staged practice message
/comm practice send   Preview, confirm and simulate one delivery (no real email)
/comm practice status Show the local practice outcome
/comm practice reconcile Check a simulated receipt after uncertain delivery
/comm practice discard Discard an unsent practice draft
/comm calendar connect Authorize a separate read-only Google Calendar session
/comm calendar status  Show the verified Calendar account and timezone
/comm calendar upcoming Preview one bounded page of upcoming events after approval
/comm calendar disconnect Discard local Calendar access
/comm calendar revoke  Request Google Calendar OAuth revocation
/comm calendar practice list      List synthetic local fixture events
/comm calendar practice invite    Stage a synthetic invitation (no sharing)
/comm calendar practice edit      Stage an exact fixture event/series edit
/comm calendar practice preview   Show before/after and each occurrence
/comm calendar practice apply     Confirm and simulate one local change
/comm calendar practice status    Show the local practice outcome
/comm calendar practice reconcile Check uncertain local receipt only
/comm calendar practice discard   Discard unsimulated change
/comm media status     Read local Windows current media playback status after approval
/comm help            Show communication preview commands
Only From, Subject and Date are displayed. Header content is untrusted.
Real Gmail connection has no body, attachment, send, deletion, refresh token, or model-callable tool.
Practice is separately local-only; synthetic recipients and generated attachment only.
Calendar reads only title, time, recurrence/status and bounded identity metadata.
Calendar practice uses a separate synthetic local calendar; no real invitations, calendar edits or sharing.
Media reads only current Windows source and playback status, not media content.
Content may remain visible in terminal scrollback. NEON does not save/upload it."""


class CommunicationCommands:
    def __init__(self, console, *, session=None, practice=None, calendar=None, media=None, calendar_practice=None, clock=monotonic):
        self.console = console
        self.session = session if session is not None else CommunicationSession(clock=clock)
        self._clock = clock
        self.practice = practice if practice is not None else DraftPractice(clock=clock)
        self.calendar = calendar if calendar is not None else CalendarSession(clock=clock)
        self.media = media if media is not None else MediaReader()
        self.calendar_practice = calendar_practice if calendar_practice is not None else CalendarPractice(clock=clock)

    def clear(self):
        self.session.clear()
        self.practice.clear()
        self.calendar.clear()
        self.calendar_practice.clear()

    def _print(self, text):
        self.console.print(text, markup=False, highlight=False)

    def _account(self):
        account = self.session.status()
        if account is None:
            raise ConnectorError("not_connected")
        return account

    def _show_draft(self, draft):
        binding = draft.binding
        self._print("LOCAL PRACTICE ONLY — no real email will be sent.")
        self._print(f"Operation: {binding.operation_id}")
        self._print(f"From: {binding.account.address}")
        self._print(f"To: {binding.recipient.address}")
        self._print(f"Subject: {draft.subject}")
        self._print("Body (exact plain-text content):")
        self._print(draft.body)
        if draft.attachment is None:
            self._print("Attachment: none.")
        else:
            self._print(f"Attachment: {draft.attachment.name} · {draft.attachment.size} bytes · SHA-256 {draft.attachment.digest} (generated sample).")
        self._print(f"MIME SHA-256: {binding.wire_digest}")
        self._print(f"Preview expires in {max(0, ceil(draft.expires_at - self._clock()))}s. No upload or network request.")

    def _practice_outcome(self, outcome):
        if outcome is None:
            self._print("No active practice operation.")
            return
        labels = {
            "staged": "Draft staged; no simulated delivery attempted.",
            "approved": "Preview approved; no simulated delivery attempted.",
            "discarded": "Unsent practice draft discarded.",
            "expired": "Practice preview expired; create a fresh draft.",
            "not_attempted": "Preflight failed or was cancelled before delivery; no effect attempted.",
            "uncertain": "Simulated receipt uncertain. No second delivery; use practice reconcile.",
            "simulated_accepted": "Local fixture accepted the practice message. No real email was sent.",
        }
        self._print(f"Practice {outcome.operation_id[:12]}: {labels[outcome.state]}")

    def _practice(self, action):
        if action == "draft":
            if self.practice.preview() is not None:
                raise DraftError("busy")
            self._print("Create a synthetic local draft. Only these practice recipients are accepted:")
            for contact in PRACTICE_RECIPIENTS:
                self._print(contact.address)
            recipient = self.console.input("Exact practice recipient: ").strip()
            if recipient not in [item.address for item in PRACTICE_RECIPIENTS]:
                raise DraftError("recipient")
            subject = self.console.input("Subject: ")
            self._print("Enter plain-text body, ending with a line containing only a dot (.).")
            lines = []
            size = 0
            while True:
                line = self.console.input("Body> ")
                if line == ".":
                    break
                # Enforce the cap while composing, not just at serialization.
                try:
                    size += len(line.encode("utf-8")) + 1
                except UnicodeError:
                    raise DraftError("content") from None
                if size > MAX_BODY_BYTES or len(lines) >= MAX_BODY_LINES - 1:
                    raise DraftError("content")
                lines.append(line)
            choice = self.console.input("Include generated sample attachment? [y/N] ").strip().casefold()
            if choice not in {"", "n", "y"}:
                raise DraftError("attachment")
            draft = self.practice.stage(recipient, subject, "\n".join(lines), attachment=SampleAttachment() if choice == "y" else None)
            self._show_draft(draft)
        elif action in {"preview", "send"}:
            draft = self.practice.preview()
            if draft is None:
                raise DraftError("missing")
            self._show_draft(draft)
            if action == "send":
                answer = self.console.input(f"To simulate this exact preview once, type {draft.confirmation}: ")
                approval = self.practice.approve(draft, answer)
                self._practice_outcome(self.practice.deliver(draft, approval))
        elif action == "status":
            self._practice_outcome(self.practice.status())
        elif action == "reconcile":
            self._practice_outcome(self.practice.reconcile())
        elif action == "discard":
            self._practice_outcome(self.practice.discard())
        else:
            self._print(COMM_HELP)

    def _show_event_spec(self, label, spec):
        self._print(f"{label}: {spec.title}")
        self._print(f"  Exact synthetic guests: {', '.join(spec.guests)}")
        self._print(f"  Timezone: {spec.zone}; " + ("single occurrence" if spec.weeks == 1 else f"weekly, {spec.weeks} occurrences"))
        for i, slot in enumerate(occurrences(spec), 1):
            self._print(f"  {i}. {slot.start_local} → {slot.end_local}")
            self._print(f"     UTC: {slot.start_utc} → {slot.end_utc}")

    def _show_calendar_snapshot(self, snapshot):
        self._print(f"LOCAL SYNTHETIC CALENDAR: {snapshot.calendar_id} · {snapshot.owner} · revision {snapshot.revision}")
        for record in snapshot.events:
            self._print(f"Event {record.event_id} · revision {record.revision}")
            self._show_event_spec("Current", record.spec)
        self._print("No real calendar was read.")

    def _show_calendar_change(self, preview):
        change = preview.change
        self._print("LOCAL CALENDAR PRACTICE ONLY — no real event or invitation will be created, edited or sent.")
        self._print(f"Calendar: {change.calendar_id} · {change.owner} · revision {change.calendar_revision}")
        self._print(f"Operation {change.operation_id}: {change.action} {change.target_id} ({change.scope})")
        if change.before:
            self._print(f"Existing revision {change.before.revision} → {change.before.revision + 1}")
            self._show_event_spec("BEFORE", change.before.spec)
        self._show_event_spec("AFTER", change.after)
        self._print(f"Exact change SHA-256: {preview.digest}")
        self._print(f"Preview expires in {max(0, ceil(preview.expires_at - self._clock()))}s.")

    def _calendar_practice_outcome(self, outcome):
        if outcome is None:
            self._print("No active Calendar practice operation.")
            return
        labels = {
            "staged": "Change staged; no simulated effect.",
            "discarded": "Staged Calendar change discarded.",
            "expired": "Calendar practice preview expired.",
            "not_attempted": "Preflight failed or was cancelled before attempting the fixture change.",
            "uncertain": "Local fixture receipt uncertain; no repeat. Use /comm calendar practice reconcile.",
            "simulated_applied": "Local fixture change applied. No real calendar event, invitation or notification.",
        }
        self._print(f"Calendar practice {outcome.operation_id[:12]}: {labels[outcome.state]}")

    def _calendar_practice(self, action):
        service = self.calendar_practice
        if action == "list":
            self._show_calendar_snapshot(service.snapshot())
        elif action in {"invite", "edit"}:
            if service.preview() is not None or (service.status() is not None and service.status().state == "uncertain"):
                raise CalendarPracticeError("busy")
            before, scope = None, None
            self._print("Compose a local synthetic Calendar change. No real invitation or event edit.")
            if action == "edit":
                snapshot = service.snapshot()
                self._show_calendar_snapshot(snapshot)
                target = self.console.input("Exact fixture event ID: ").strip()
                before = next((row for row in snapshot.events if row.event_id == target), None)
                if before is None:
                    raise CalendarPracticeError("identity")
                scope = self.console.input("Exact scope (event for single, series for ALL recurring occurrences): ").strip()
                if scope != ("series" if before.spec.weeks > 1 else "event"):
                    raise CalendarPracticeError("recurrence")
                self._print(f"Recurrence count remains {before.spec.weeks}. Supply the complete replacement fields.")
            self._print("Only these synthetic guest addresses are accepted:")
            for guest in GUESTS:
                self._print(guest)
            guests = tuple(x.strip() for x in self.console.input("Exact guest email(s), separated by commas: ").split(","))
            title = self.console.input("Event title: ")
            zone = self.console.input("IANA timezone (e.g. Asia/Kolkata): ").strip()
            self._print("Use explicit local ISO date/time with seconds and offset, e.g. 2027-01-09T10:00:00+05:30.")
            start = self.console.input("Start: ").strip()
            end = self.console.input("End: ").strip()
            if before is None:
                answer = self.console.input(f"Number of weekly occurrences (1 for single; 2–{MAX_WEEKS} for weekly): ").strip()
                if answer not in {str(x) for x in range(1, MAX_WEEKS + 1)}:
                    raise CalendarPracticeError("recurrence")
                weeks = int(answer)
            else:
                weeks = before.spec.weeks
            preview = service.stage(make_spec(title, guests, zone, start, end, weeks), before=before, scope=scope)
            self._show_calendar_change(preview)
        elif action in {"preview", "apply"}:
            preview = service.preview()
            if preview is None:
                raise CalendarPracticeError("missing")
            self._show_calendar_change(preview)
            if action == "apply":
                answer = self.console.input(f"Type {preview.confirmation} to apply this exact local change once: ")
                self._calendar_practice_outcome(service.apply(preview, answer))
        elif action == "status":
            self._calendar_practice_outcome(service.status())
        elif action == "discard":
            self._calendar_practice_outcome(service.discard())
        elif action == "reconcile":
            self._calendar_practice_outcome(service.reconcile())
        else:
            self._print(COMM_HELP)

    def _calendar(self, action):
        if action == "connect":
            if self.calendar.status() is not None:
                raise ConnectorError("already_connected")
            email = canonical_email(self.console.input("Exact intended Google Calendar address: ").strip())
            path = self.console.input("Local Google Desktop OAuth client JSON path: ").strip().strip('"')
            if self.console.input(
                f"Open separate read-only Calendar authorization for {email}? "
                "Verify the primary owned calendar; no invitations, edits or deletion. [y/N] "
            ).strip().casefold() != "y":
                self._print("Calendar connection declined.")
                return
            self._print("Complete Google authorization in the browser. Do not paste tokens or passwords into NEON.")
            account = self.calendar.connect(email, path, approved=True)
            self._print(f"Verified primary Calendar: {account.email} · {account.zone}. No events read.")
        elif action == "status":
            account = self.calendar.status()
            if account is None:
                self._print("No active Calendar session.")
            else:
                remaining = max(0, ceil(account.expires_at - self._clock()))
                self._print(f"Verified Calendar: {account.email} · {account.zone} · expires in {remaining}s. Local status only.")
        elif action == "upcoming":
            account = self.calendar.status()
            if account is None:
                raise ConnectorError("calendar_missing")
            plan = self.calendar.prepare(account)
            zone = calendar_zone(account.zone)
            try:
                self._print(f"Calendar read range: {plan.start.astimezone(zone).isoformat()} to {plan.end.astimezone(zone).isoformat()} ({account.zone}; {WINDOW_DAYS * 24} hours).")
                if self.console.input(
                    f"Read up to {EVENT_LIMIT} events overlapping this exact range for {account.email}? "
                    "Titles and times only; no descriptions, links, guests or edits. [y/N] "
                ).strip().casefold() != "y":
                    self._print("Calendar read declined.")
                    return
                preview = self.calendar.read(plan, approved=True)
            finally:
                self.calendar.discard_plan()
            self._print(f"Verified primary Calendar preview: {len(preview.events)} events. Untrusted event titles; local display only.")
            for event in preview.events:
                labels = ", ".join(label for label, enabled in (
                    ("all-day; end date exclusive", event.all_day),
                    ("recurring occurrence", event.recurring), ("tentative", event.tentative),
                ) if enabled)
                self._print(f"  {event.start} → {event.end}" + (f" ({labels})" if labels else ""))
                self._print(f"  Title: {event.title or '(no title)'}")
            if preview.more_available:
                self._print("More events may exist; no further page was read.")
            self._print("No calendar changes made. Terminal scrollback may retain displayed titles.")
        elif action == "disconnect":
            self.calendar.clear()
            self._print("Local Calendar access discarded. Google authorization may remain.")
        elif action == "revoke":
            account = self.calendar.status()
            if account is None:
                raise ConnectorError("calendar_missing")
            if self.console.input(
                f"Revoke Google OAuth access for {account.email}? This can affect other grants for the same client; "
                "both local Google sessions will be discarded. [y/N] "
            ).strip().casefold() != "y":
                self._print("Calendar revocation declined.")
                return
            try:
                self.calendar.revoke(account, approved=True)
            except (KeyboardInterrupt, ToolExecutionCancelled):
                self._print("Calendar revocation interrupted. Local Google access discarded; verify Google Account permissions.")
                return
            finally:
                self.calendar.clear()
                self.session.clear()
            self._print("Google acknowledged revocation; local Google access discarded.")
        else:
            self._print(COMM_HELP)

    def _media(self):
        if self.console.input(
            "Read Windows current media source and playback state locally? No audio, title, controls or account access. [y/N] "
        ).strip().casefold() != "y":
            self._print("Media status declined.")
            return
        result = self.media.read(approved=True)
        if result.state == "no_session":
            self._print("Windows reported no current media session.")
        else:
            self._print(f"Windows current media snapshot (untrusted source): {result.source} · {result.state}.")
        self._print("No playback action performed.")

    def handle(self, command):
        parts = command.casefold().split()
        try:
            if parts in ([], ["help"]):
                self._print(COMM_HELP)
            elif len(parts) == 2 and parts[0] == "practice":
                self._practice(parts[1])
            elif len(parts) == 3 and parts[:2] == ["calendar", "practice"]:
                self._calendar_practice(parts[2])
            elif len(parts) == 2 and parts[0] == "calendar":
                self._calendar(parts[1])
            elif parts == ["media", "status"]:
                self._media()
            elif parts == ["connect", "gmail"]:
                if self.session.status() is not None:
                    raise ConnectorError("already_connected")
                email = canonical_email(self.console.input("Exact intended Gmail address: ").strip())
                path = self.console.input("Local Google Desktop OAuth client JSON path: ").strip().strip('"')
                answer = self.console.input(
                    f"Open Google authorization for {email}? Request Gmail metadata only, "
                    "verify this account, keep access in memory until expiry. [y/N] "
                )
                if answer.strip().casefold() != "y":
                    self._print("Connection declined.")
                    return
                self._print("Complete Google authorization in the browser. Do not paste tokens or passwords into NEON.")
                account = self.session.connect(email, path, approved=True)
                self._print(f"Verified Gmail session: {account.email}. No inbox headers read.")
            elif parts == ["status"]:
                account = self.session.status()
                if account is None:
                    self._print("No active Gmail session.")
                else:
                    remaining = max(0, ceil(account.expires_at - self._clock()))
                    self._print(f"Gmail metadata session: {account.email} · expires in {remaining}s.")
                    self._print("Status is local; Google access is checked on the next approved read.")
            elif parts == ["inbox"]:
                account = self._account()
                if self.console.input(
                    f"Read up to five inbox header sets for {account.email} from Google? "
                    "Sender, subject and date will be shown locally; no bodies or attachments. [y/N] "
                ).strip().casefold() != "y":
                    self._print("Inbox read declined.")
                    return
                result = self.session.read_inbox(account, approved=True)
                self._print(f"Verified inbox preview for {account.email}: {len(result.headers)} header sets.")
                for index, header in enumerate(result.headers, 1):
                    self._print(f"{index}. Untrusted mail headers")
                    self._print(f"   From: {header.sender or '(not provided)'}")
                    self._print(f"   Subject: {header.subject or '(not provided)'}")
                    self._print(f"   Date: {header.date or '(not provided)'}")
                if result.more_available:
                    self._print("More messages exist; no further page was read.")
                self._print("No body, attachment or message content was sent to a model. Terminal scrollback may retain the headers.")
            elif parts == ["disconnect"]:
                self.session.clear()
                self.practice.clear()
                self._print("Local Gmail access discarded. Google authorization may remain; manage it in Google Account settings.")
            elif parts == ["revoke"]:
                account = self._account()
                if self.console.input(
                    f"Revoke Google OAuth access for {account.email}? This can revoke other grants/tokens for "
                    "the same OAuth client. Both local Google sessions will be discarded. [y/N] "
                ).strip().casefold() != "y":
                    self._print("Revocation declined.")
                    return
                try:
                    self.session.revoke(account, approved=True)
                except (KeyboardInterrupt, ToolExecutionCancelled):
                    self.session.clear()
                    self._print("Revocation interrupted. Local access discarded; verify Google Account permissions.")
                    return
                finally:
                    self.calendar.clear()
                self._print("Google acknowledged revocation; local access discarded.")
            else:
                self._print(COMM_HELP)
        except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
            self._print("Communication operation cancelled. No new delivery will be attempted.")
        except (ConnectorError, DraftError, CalendarPracticeError) as exc:
            self._print(str(exc))
