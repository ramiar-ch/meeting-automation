"""Which actions are due on this tick.

The daemon stores nothing about the future. Every tick derives notify, join,
leave, conflict, and adopt from the current plans, the ledger, the active
meeting, and the skip list.
"""

from dataclasses import dataclass
from datetime import datetime

from zoom_scheduler.models import Meeting
from zoom_scheduler.occurrence import occurrence_key, utc_stamp
from zoom_scheduler.policy import Plan, _overlaps

NOTIFY = "notify"
JOIN = "join"
LEAVE = "leave"


@dataclass(frozen=True)
class Active:
    key: str
    meeting_id: str | None
    leave_at: datetime
    meeting: Meeting


@dataclass(frozen=True)
class Due:
    kind: str
    key: str
    plan: Plan | None = None
    reason: str = ""
    other_key: str = ""
    other_plan: Plan | None = None
    ledger_key: str = ""
    ledger_action: str = ""

    def slot(self) -> tuple[str, str]:
        return (self.ledger_key or self.key, self.ledger_action or self.kind)


@dataclass(frozen=True)
class Scheduled:
    key: str
    action: str
    at: datetime
    title: str

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.key, self.action, utc_stamp(self.at))


def due_actions(
    plans: list[Plan],
    ledger: set[tuple[str, str]],
    active: Active | None,
    skips: set[str],
    now: datetime,
    overlap_strategy: str,
) -> list[Due]:
    """Actions to run now, in the order they should happen."""

    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    strategy = overlap_strategy if overlap_strategy in {"finish_current", "switch_on_start"} else "finish_current"
    by_key = {occurrence_key(plan.meeting): plan for plan in plans}
    actions: list[Due] = []
    seen = set(ledger)
    current_key = active.key if active is not None else None
    current_leave = active.leave_at if active is not None else None
    current_meeting_id = active.meeting_id if active is not None else None

    def remember(key: str, action: str) -> None:
        seen.add((key, action))

    def already(key: str, action: str) -> bool:
        return (key, action) in seen

    if current_key is not None:
        plan = by_key.get(current_key)
        if current_key in skips or (plan is not None and plan.skip_reason):
            reason = "skipped" if current_key in skips else (plan.skip_reason or "skipped")
            actions.append(Due("leave", current_key, plan, reason=reason, ledger_action=LEAVE))
            remember(current_key, LEAVE)
            current_key = None
        elif plan is None:
            adopted = _adoption_target(plans, current_meeting_id, skips, now)
            if adopted is not None:
                new_key = occurrence_key(adopted.meeting)
                actions.append(
                    Due("adopt", new_key, adopted, reason=current_key, ledger_action=JOIN)
                )
                remember(new_key, JOIN)
                current_key = new_key
            elif current_leave is not None and now >= current_leave:
                actions.append(
                    Due("leave", active.key, None, reason="scheduled_end", ledger_action=LEAVE)
                )
                remember(active.key, LEAVE)
                current_key = None
            else:
                actions.append(Due("leave", active.key, None, reason="removed", ledger_action=LEAVE))
                remember(active.key, LEAVE)
                current_key = None
        elif plan.leave_at is not None and now >= plan.leave_at:
            actions.append(Due("leave", current_key, plan, reason="scheduled_end", ledger_action=LEAVE))
            remember(current_key, LEAVE)
            current_key = None

    for plan in _candidates(plans, skips):
        key = occurrence_key(plan.meeting)
        if plan.notify_at is None or plan.join_at is None or plan.leave_at is None:
            continue
        if already(key, NOTIFY) or now >= plan.leave_at or plan.notify_at >= plan.join_at:
            continue
        if plan.notify_at <= now < plan.join_at:
            actions.append(Due("notify", key, plan, ledger_action=NOTIFY))
            remember(key, NOTIFY)
        elif now >= plan.join_at:
            actions.append(Due("notify_missed", key, plan, ledger_action=NOTIFY))
            remember(key, NOTIFY)

    pending = _pending_joins(plans, skips, seen, current_key, now)
    if not pending:
        return actions

    if current_key is None:
        chosen = pending[-1] if strategy == "switch_on_start" else pending[0]
        chosen_key = occurrence_key(chosen.meeting)
        actions.append(Due("join", chosen_key, chosen, ledger_action=JOIN))
        remember(chosen_key, JOIN)
        if strategy == "finish_current":
            for other in pending:
                if occurrence_key(other.meeting) == chosen_key:
                    continue
                if _overlaps(chosen, other):
                    _add_conflict(actions, seen, chosen, other)
        return actions

    current_plan = by_key[current_key]
    if strategy == "switch_on_start":
        for other in pending:
            other_key = occurrence_key(other.meeting)
            later = (other.join_at, other_key) > (current_plan.join_at, current_key)
            if later and _overlaps(current_plan, other):
                _add_conflict(actions, seen, current_plan, other)
        for other in pending:
            other_key = occurrence_key(other.meeting)
            if (other.join_at, other_key) <= (current_plan.join_at, current_key):
                continue
            if not _overlaps(current_plan, other):
                continue
            _add_conflict(actions, seen, current_plan, other)
            actions.append(
                Due(
                    "leave",
                    current_key,
                    current_plan,
                    reason=f"switched_to:{other_key}",
                    ledger_action=LEAVE,
                )
            )
            remember(current_key, LEAVE)
            actions.append(Due("join", other_key, other, ledger_action=JOIN))
            remember(other_key, JOIN)
            current_key = other_key
            current_plan = other
        return actions

    for other in pending:
        if _overlaps(current_plan, other):
            _add_conflict(actions, seen, current_plan, other)
    return actions


def planned_schedule(
    plans: list[Plan],
    ledger: set[tuple[str, str]],
    skips: set[str],
    now: datetime,
    active_key: str | None,
) -> list[Scheduled]:
    """Notify, join, and leave times still ahead of us. Status prints these."""

    items: list[Scheduled] = []
    for plan in _candidates(plans, skips):
        if plan.notify_at is None or plan.join_at is None or plan.leave_at is None:
            continue
        if plan.leave_at <= now:
            continue
        key = occurrence_key(plan.meeting)
        title = plan.meeting.title
        if (key, NOTIFY) not in ledger and now < plan.join_at and plan.notify_at < plan.join_at:
            items.append(Scheduled(key, NOTIFY, plan.notify_at, title))
        if (key, JOIN) not in ledger:
            items.append(Scheduled(key, JOIN, plan.join_at, title))
        if (key, LEAVE) not in ledger and (key == active_key or (key, JOIN) not in ledger):
            items.append(Scheduled(key, LEAVE, plan.leave_at, title))
    items.sort(key=lambda item: (item.at, item.action, item.key))
    return items


def conflict_identity(left: Plan, right: Plan) -> tuple[str, str, datetime]:
    """One ledger slot per unordered pair. The earlier join time comes first."""

    left_key = occurrence_key(left.meeting)
    right_key = occurrence_key(right.meeting)
    if (left.join_at, left_key) <= (right.join_at, right_key):
        first, second = left_key, right_key
    else:
        first, second = right_key, left_key
    leave_at = max(left.leave_at, right.leave_at)
    return first, f"conflict:{second}", leave_at


def _candidates(plans: list[Plan], skips: set[str]) -> list[Plan]:
    chosen: list[Plan] = []
    for plan in plans:
        if plan.skip_reason is not None or plan.join_at is None or plan.leave_at is None:
            continue
        if occurrence_key(plan.meeting) in skips:
            continue
        chosen.append(plan)
    return chosen


def _pending_joins(
    plans: list[Plan],
    skips: set[str],
    seen: set[tuple[str, str]],
    current_key: str | None,
    now: datetime,
) -> list[Plan]:
    pending: list[Plan] = []
    for plan in _candidates(plans, skips):
        key = occurrence_key(plan.meeting)
        if key == current_key or (key, JOIN) in seen:
            continue
        if plan.join_at is None or plan.leave_at is None:
            continue
        if plan.join_at <= now < plan.leave_at:
            pending.append(plan)
    pending.sort(key=lambda plan: (plan.join_at, occurrence_key(plan.meeting)))
    return pending


def _adoption_target(
    plans: list[Plan],
    meeting_id: str | None,
    skips: set[str],
    now: datetime,
) -> Plan | None:
    if not meeting_id:
        return None
    found: list[Plan] = []
    for plan in _candidates(plans, skips):
        zoom = plan.meeting.zoom
        if zoom is None or zoom.meeting_id != meeting_id:
            continue
        if plan.join_at is None or plan.leave_at is None:
            continue
        if plan.join_at <= now < plan.leave_at:
            found.append(plan)
    if not found:
        return None
    found.sort(key=lambda plan: (plan.join_at, occurrence_key(plan.meeting)))
    return found[0]


def _add_conflict(
    actions: list[Due],
    seen: set[tuple[str, str]],
    left: Plan,
    right: Plan,
) -> None:
    if left.join_at is None or right.join_at is None or left.leave_at is None or right.leave_at is None:
        return
    if not _overlaps(left, right):
        return
    ledger_key, ledger_action, _leave = conflict_identity(left, right)
    if (ledger_key, ledger_action) in seen:
        return
    seen.add((ledger_key, ledger_action))
    actions.append(
        Due(
            "conflict",
            occurrence_key(left.meeting),
            left,
            other_key=occurrence_key(right.meeting),
            other_plan=right,
            ledger_key=ledger_key,
            ledger_action=ledger_action,
        )
    )
