"""Single-threaded poll and tick loop.

Jobs are not stored. Each tick derives what is due from the current plans
and the ledger, so a restart, a reschedule, or a wake uses the same rules.
"""

import logging
import signal
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta, tzinfo

from zoom_scheduler.actions import Due, conflict_identity, due_actions, planned_schedule
from zoom_scheduler.audit import flush_logs, log_decision, quoted
from zoom_scheduler.calendar_sources.collect import FetchReport, fetch_meetings
from zoom_scheduler.config import Settings, resolve_timezone
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.events import Bus, log_event
from zoom_scheduler.joiners.dry_run import DryRunJoiner
from zoom_scheduler.models import Meeting
from zoom_scheduler.notifier.base import Notifier, scrub_notification
from zoom_scheduler.occurrence import occurrence_key, parse_utc, utc_iso
from zoom_scheduler.policy import Plan, plan_meetings, visible_plans
from zoom_scheduler.snapshot import (
    active_for,
    active_from_snapshot,
    active_to_json,
    empty_snapshot,
    plan_to_json,
    plans_from_snapshot,
    scheduled_to_json,
    source_to_json,
)
from zoom_scheduler.state import State

log = logging.getLogger("zoom_scheduler.daemon")
Fetch = Callable[[Settings, datetime, datetime], FetchReport]
Clock = Callable[[], datetime]
Sleeper = Callable[[float], None]


def system_clock() -> datetime:
    return datetime.now().astimezone()


class Daemon:
    def __init__(
        self,
        settings: Settings,
        *,
        joiner,
        notifier: Notifier,
        state: State,
        once: bool = False,
        debug: bool = False,
        fetch: Fetch | None = None,
        clock: Clock | None = None,
        sleep: Sleeper | None = None,
        bus: Bus | None = None,
    ) -> None:
        self.settings = settings
        self.joiner = joiner
        self.notifier = notifier
        self.state = state
        self.once = once
        self.debug = debug
        self.fetch = fetch or fetch_meetings
        self._clock = clock or system_clock
        self._sleep_fn = sleep or self._default_sleep
        self.bus = bus or Bus()
        self.bus.subscribe(log_event)
        self.zone: tzinfo = resolve_timezone(settings.timezone)
        self.plans: list[Plan] = []
        self.active = None
        self._outage = False
        self._sources: list[dict] = []
        self._conflicts: list[dict] = []
        self._last_poll_at: datetime | None = None
        self._last_tick_at: datetime | None = None
        self._last_dues: list[Due] = []
        self._schedule = []
        self._stop = False
        self._previous_signals: dict = {}

    def request_stop(self) -> None:
        self._stop = True

    def serve(self) -> int:
        if not self.state.acquire_lock():
            print(
                f"zoom-scheduler is already running (lock: {self.state.lock_path})",
                file=sys.stderr,
            )
            return 2
        code = 0
        try:
            if not self.once:
                self._install_signals()
            self.bootstrap()
            now = self._clock()
            self._last_tick_at = now
            code = self.poll(now)
            self.tick(now)
            if self.once:
                print(self.format_once())
                return code
            while not self._stop:
                self._sleep_fn(float(self.settings.tick_seconds))
                if self._stop:
                    break
                now = self._clock()
                gap = (now - self._last_tick_at).total_seconds() if self._last_tick_at else 0
                if gap > 2 * self.settings.tick_seconds:
                    log_decision(f"WAKE_DETECTED gap_seconds={gap:.0f}")
                    self.poll(now)
                elif self._poll_due(now):
                    self.poll(now)
                self.tick(now)
                self._last_tick_at = now
            return 0
        finally:
            try:
                self._save(self._clock())
            except Exception:
                log.exception("could not write snapshot")
            flush_logs()
            self._restore_signals()
            self.state.release_lock()

    def bootstrap(self) -> None:
        payload = self.state.read_snapshot() or empty_snapshot()
        self.plans = plans_from_snapshot(payload)
        self._outage = bool(payload.get("outage"))
        self._sources = list(payload.get("sources") or [])
        self._conflicts = list(payload.get("recent_conflicts") or [])
        last = payload.get("last_poll_at")
        if isinstance(last, str) and last:
            self._last_poll_at = parse_utc(last)
        active = active_from_snapshot(payload)
        ledger = self.state.ledger()
        if active is not None and (active.key, "leave") not in ledger:
            self.active = active
            self.joiner.restore(active.meeting)
        else:
            self.active = None
            self.joiner.restore(None)

    def poll(self, now: datetime) -> int:
        self.state.gc(now)
        started = time.monotonic()
        ledger = self.state.ledger()
        skips = self.state.skip_keys()
        active_key = self.active.key if self.active is not None else None
        before = {
            item.identity
            for item in planned_schedule(self.plans, ledger, skips, now, active_key)
        }
        try:
            report = self.fetch(
                self.settings,
                now - timedelta(hours=1),
                now + timedelta(days=self.settings.lookahead_days),
            )
        except ConfigError:
            raise
        self._sources = [source_to_json(source) for source in report.sources]
        ok = [source for source in report.sources if source.ok]
        failed = [source for source in report.sources if not source.ok]
        for source in failed:
            logging.getLogger("zoom_scheduler.calendar").warning(
                "%s failed: %s", source.source, source.detail
            )
        if not ok:
            names = ",".join(source.source for source in report.sources) or "none"
            if not self._outage:
                self._outage = True
                log_decision(f"OUTAGE sources={names}")
                self._safe_notify(
                    "Zoom scheduler",
                    "All calendars failed. Keeping the last schedule.",
                )
            self._log_poll(started, meetings=0, plans=len(self.plans), added=0, removed=0)
            self._last_poll_at = now
            self._save(now)
            return 2
        if self._outage:
            names = ",".join(source.source for source in ok)
            log_decision(f"RECOVERED sources={names}")
            self._outage = False
        horizon = now + timedelta(days=self.settings.lookahead_days)
        previous_keys = {
            occurrence_key(plan.meeting) for plan in self.plans if plan.skip_reason is None
        }
        new_plans = visible_plans(
            plan_meetings(list(report.meetings), self.settings.policy(), now),
            now,
            horizon,
        )
        self.plans = new_plans
        after = {
            item.identity
            for item in planned_schedule(self.plans, ledger, skips, now, active_key)
        }
        self._log_poll(
            started,
            meetings=len(report.meetings),
            plans=len(new_plans),
            added=len(after - before),
            removed=len(before - after),
        )
        for plan in new_plans:
            if plan.skip_reason is not None:
                continue
            key = occurrence_key(plan.meeting)
            if key not in previous_keys:
                self.bus.emit("meeting_scheduled", plan.meeting, plan, key)
        self._last_poll_at = now
        self._refresh_active()
        self._save(now)
        return 1 if failed else 0

    def tick(self, now: datetime) -> list[Due]:
        dues = due_actions(
            self.plans,
            self.state.ledger(),
            self.active,
            self.state.skip_keys(),
            now,
            self.settings.overlap_strategy,
        )
        log.debug("due %s", [(due.kind, due.key, due.reason) for due in dues])
        for due in dues:
            self._execute(due, now)
        self._refresh_active()
        self._save(now)
        self._last_dues = dues
        return dues

    def format_once(self) -> str:
        lines = ["This tick"]
        if not self._last_dues:
            lines.append("  nothing due")
        else:
            for due in self._last_dues:
                title = due.plan.meeting.title if due.plan is not None else ""
                reason = f"  {due.reason}" if due.reason else ""
                lines.append(f"  {due.kind}  {due.key}  {title}{reason}")
        lines.append("")
        lines.append("Planned actions")
        if not self._schedule:
            lines.append("  none")
        else:
            for item in self._schedule:
                local = item.at.astimezone(self.zone)
                lines.append(f"  {local:%Y-%m-%d %H:%M}  {item.action:<6}  {item.title}  {item.key}")
        return "\n".join(lines)

    def _execute(self, due: Due, now: datetime) -> None:
        if due.kind == "notify":
            self._notify(due, now)
        elif due.kind == "notify_missed":
            self._notify_missed(due, now)
        elif due.kind == "join":
            self._join(due, now)
        elif due.kind == "leave":
            self._leave(due, now)
        elif due.kind == "adopt":
            self._adopt(due, now)
        elif due.kind == "conflict":
            self._conflict(due, now)

    def _notify(self, due: Due, now: datetime) -> None:
        plan = due.plan
        if plan is None or plan.join_at is None:
            return
        meeting = plan.meeting
        when = plan.join_at.astimezone(self.zone)
        title = " ".join(meeting.title.split()) or "Zoom meeting"
        body = f"Joining at {when:%H:%M}"
        self.state.record(due.key, "notify", now, "", plan.leave_at)
        self._safe_notify(title, body)
        self.bus.emit("meeting_notified", meeting, plan, due.key)
        log_decision(f"NOTIFY key={due.key} title={quoted(title)} at={utc_iso(plan.notify_at or when)}")

    def _notify_missed(self, due: Due, now: datetime) -> None:
        leave_at = due.plan.leave_at if due.plan is not None else None
        self.state.record(due.key, "notify", now, "missed", leave_at)
        log_decision(f"NOTIFY_MISSED key={due.key}")

    def _join(self, due: Due, now: datetime) -> None:
        plan = due.plan
        if plan is None or plan.meeting.zoom is None or plan.join_at is None:
            log_decision(f"JOIN_DRY key={due.key} error=no-target")
            self.state.record(due.key, "join", now, "no-target", None)
            return
        meeting = plan.meeting
        self.active = active_for(plan)
        late = now >= meeting.start
        details = "late" if late else ""
        self.state.record(due.key, "join", now, details, plan.leave_at)
        self._save(now)
        self.bus.emit("meeting_joining", meeting, plan, due.key)
        self.joiner.join(meeting, meeting.zoom)
        self.bus.emit("meeting_joined", meeting, plan, due.key)
        note = ""
        late_note = next((item for item in plan.notes if item.startswith("in progress")), "")
        if late and late_note:
            note = " note=" + quoted(late_note)
        secret = ""
        if self.debug and meeting.zoom.passcode:
            secret = f" passcode={meeting.zoom.passcode}"
        verb = "JOIN_DRY" if isinstance(self.joiner, DryRunJoiner) else "JOIN"
        log_decision(
            f"{verb} key={due.key} title={quoted(meeting.title)} "
            f"join_at={utc_iso(plan.join_at)} late={str(late).lower()}{note}{secret}"
        )

    def _leave(self, due: Due, now: datetime) -> None:
        meeting = self._meeting_for(due)
        leave_at = None
        if due.plan is not None and due.plan.leave_at is not None:
            leave_at = due.plan.leave_at
        elif self.active is not None:
            leave_at = self.active.leave_at
        self.state.record(due.key, "leave", now, due.reason, leave_at)
        self.active = None
        self._save(now)
        if meeting is not None:
            if due.reason == "skipped" or (due.plan is not None and due.plan.skip_reason):
                self.bus.emit("meeting_skipped", meeting, due.plan, due.key)
            else:
                self.bus.emit("meeting_left", meeting, due.plan, due.key)
            self.joiner.leave(meeting, due.reason)
        verb = "LEAVE_DRY" if isinstance(self.joiner, DryRunJoiner) else "LEAVE"
        log_decision(f"{verb} key={due.key} reason={due.reason}")

    def _adopt(self, due: Due, now: datetime) -> None:
        plan = due.plan
        if plan is None:
            return
        previous = due.reason
        self.active = active_for(plan)
        self.joiner.restore(plan.meeting)
        self.state.record(due.key, "join", now, "adopted", plan.leave_at)
        self._save(now)
        self.bus.emit("meeting_joined", plan.meeting, plan, due.key)
        log_decision(f"ADOPT key={due.key} previous={previous}")

    def _conflict(self, due: Due, now: datetime) -> None:
        if due.plan is None or due.other_plan is None:
            return
        ledger_key, ledger_action, leave_at = conflict_identity(due.plan, due.other_plan)
        self.state.record(ledger_key, ledger_action, now, self.settings.overlap_strategy, leave_at)
        a_title = " ".join(due.plan.meeting.title.split()) or "(untitled)"
        b_title = " ".join(due.other_plan.meeting.title.split()) or "(untitled)"
        if self.settings.overlap_strategy == "switch_on_start":
            detail = "Switching to the one that is starting."
        else:
            detail = "Staying in the current meeting until it ends."
        self._safe_notify("Overlapping Zoom meetings", f"{a_title} overlaps {b_title}. {detail}")
        self.bus.emit("meeting_conflict", due.other_plan.meeting, due.other_plan, due.other_key)
        log_decision(
            f"CONFLICT a={due.key} b={due.other_key} strategy={self.settings.overlap_strategy}"
        )
        self._conflicts.append(
            {
                "a": due.key,
                "b": due.other_key,
                "a_title": a_title,
                "b_title": b_title,
                "strategy": self.settings.overlap_strategy,
                "at": utc_iso(now),
            }
        )
        self._conflicts = self._conflicts[-20:]

    def _meeting_for(self, due: Due) -> Meeting | None:
        if due.plan is not None:
            return due.plan.meeting
        if self.active is not None:
            return self.active.meeting
        return None

    def _refresh_active(self) -> None:
        if self.active is None:
            return
        for plan in self.plans:
            if occurrence_key(plan.meeting) == self.active.key and plan.leave_at is not None:
                self.active = active_for(plan)
                self.joiner.restore(plan.meeting)
                return

    def _save(self, now: datetime) -> None:
        active_key = self.active.key if self.active is not None else None
        schedule = planned_schedule(
            self.plans,
            self.state.ledger(),
            self.state.skip_keys(),
            now,
            active_key,
        )
        self._schedule = schedule
        self.state.write_snapshot(
            {
                "last_poll_at": utc_iso(self._last_poll_at) if self._last_poll_at else None,
                "outage": self._outage,
                "sources": self._sources,
                "plans": [plan_to_json(plan) for plan in self.plans],
                "active": active_to_json(self.active),
                "planned_actions": scheduled_to_json(schedule),
                "recent_conflicts": self._conflicts[-20:],
            }
        )

    def _safe_notify(self, title: str, body: str) -> None:
        try:
            self.notifier.notify(scrub_notification(title), scrub_notification(body))
        except Exception:
            log.exception("notification failed")

    def _poll_due(self, now: datetime) -> bool:
        if self._last_poll_at is None:
            return True
        return now - self._last_poll_at >= timedelta(minutes=self.settings.poll_interval_minutes)

    def _log_poll(self, started: float, *, meetings: int, plans: int, added: int, removed: int) -> None:
        elapsed = int((time.monotonic() - started) * 1000)
        log_decision(
            f"POLL duration_ms={elapsed} meetings={meetings} plans={plans} added={added} removed={removed}"
        )

    def _default_sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self._stop and time.monotonic() < end:
            time.sleep(min(1.0, max(0.0, end - time.monotonic())))

    def _install_signals(self) -> None:
        def handle(signum, _frame) -> None:
            self._stop = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            self._previous_signals[sig] = signal.signal(sig, handle)

    def _restore_signals(self) -> None:
        for sig, previous in self._previous_signals.items():
            signal.signal(sig, previous)
        self._previous_signals.clear()
