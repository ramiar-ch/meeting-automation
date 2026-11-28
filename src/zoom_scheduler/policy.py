"""Pure join and leave decisions.

Overlap strategy is recorded and overlaps are flagged. Choosing which
meeting to stay in is the scheduler's job, in the next milestone.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from zoom_scheduler.models import Meeting

SKIP_NO_ZOOM = "no zoom link"
SKIP_DECLINED = "declined"
SKIP_ALL_DAY = "all-day"
SKIP_OPT_OUT = "opt-out"


@dataclass(frozen=True)
class Policy:
    join_lead: timedelta = timedelta(minutes=1)
    notify_lead: timedelta = timedelta(minutes=5)
    leave_grace: timedelta = timedelta(minutes=5)
    hard_cap: timedelta = timedelta(hours=3)
    opt_out_keyword: str = "#nojoin"
    late_join_remaining_fraction: float = 0.5
    overlap_strategy: str = "finish_current"


@dataclass(frozen=True)
class Plan:
    meeting: Meeting
    notify_at: datetime | None
    join_at: datetime | None
    leave_at: datetime | None
    skip_reason: str | None
    notes: tuple[str, ...] = ()


def attendance_window(meeting: Meeting, policy: Policy) -> tuple[datetime, datetime, datetime]:
    """Notify time, join time, and leave time for one meeting.

    Leave is the earlier of (scheduled end + grace) and (start + hard cap).
    """

    join_at = meeting.start - policy.join_lead
    notify_at = join_at - policy.notify_lead
    leave_at = min(meeting.end + policy.leave_grace, meeting.start + policy.hard_cap)
    if leave_at < join_at:
        leave_at = join_at
    return notify_at, join_at, leave_at


def skip_reason(meeting: Meeting, policy: Policy) -> str | None:
    """Why this event is not joined. None means it passes the join rules."""

    if meeting.zoom is None:
        return SKIP_NO_ZOOM
    if meeting.declined:
        return SKIP_DECLINED
    if meeting.all_day:
        return SKIP_ALL_DAY
    keyword = policy.opt_out_keyword
    if keyword and keyword.casefold() in f"{meeting.title}\n{meeting.description}".casefold():
        return SKIP_OPT_OUT
    return None


def plan_meetings(meetings: list[Meeting], policy: Policy, now: datetime) -> list[Plan]:
    """Plan every meeting. `now` must be timezone-aware."""

    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    plans: list[Plan] = []
    for meeting in meetings:
        reason = skip_reason(meeting, policy)
        if reason is not None:
            plans.append(Plan(meeting, None, None, None, reason))
            continue
        notify_at, join_at, leave_at = attendance_window(meeting, policy)
        notes: list[str] = []
        if meeting.start <= now < meeting.end:
            duration = meeting.end - meeting.start
            remaining = meeting.end - now
            under_half = (
                duration > timedelta(0)
                and remaining / duration < policy.late_join_remaining_fraction
            )
            if under_half:
                notes.append("in progress, under half remaining; still join")
            else:
                notes.append("in progress")
        plans.append(Plan(meeting, notify_at, join_at, leave_at, None, tuple(notes)))
    return _annotate_overlaps(plans)


def visible_plans(plans: list[Plan], now: datetime, horizon: datetime) -> list[Plan]:
    """Zoom meetings that have not finished, including ones the policy skips."""

    visible: list[Plan] = []
    for plan in plans:
        meeting = plan.meeting
        if meeting.zoom is None or meeting.start >= horizon:
            continue
        if plan.skip_reason is not None:
            if meeting.end > now:
                visible.append(plan)
            continue
        if plan.leave_at is not None and plan.leave_at > now:
            visible.append(plan)
    visible.sort(key=lambda plan: (plan.meeting.start, plan.meeting.title.casefold()))
    return visible


def _annotate_overlaps(plans: list[Plan]) -> list[Plan]:
    joining = [index for index, plan in enumerate(plans) if plan.skip_reason is None]
    overlapped = set()
    for left, index_a in enumerate(joining):
        plan_a = plans[index_a]
        for index_b in joining[left + 1 :]:
            plan_b = plans[index_b]
            if _overlaps(plan_a, plan_b):
                overlapped.add(index_a)
                overlapped.add(index_b)
    if not overlapped:
        return plans
    note = "overlaps another Zoom meeting; the overlap strategy is not applied yet"
    annotated: list[Plan] = []
    for index, plan in enumerate(plans):
        if index in overlapped:
            annotated.append(replace(plan, notes=plan.notes + (note,)))
        else:
            annotated.append(plan)
    return annotated


def _overlaps(left: Plan, right: Plan) -> bool:
    if left.join_at is None or left.leave_at is None:
        return False
    if right.join_at is None or right.leave_at is None:
        return False
    return left.join_at < right.leave_at and right.join_at < left.leave_at
