"""Match a skip/unskip query to one occurrence."""

from zoom_scheduler.occurrence import normalize_key, occurrence_key
from zoom_scheduler.policy import Plan
from zoom_scheduler.state import Skip


def match_plans(query: str, plans: list[Plan]) -> list[Plan]:
    text = query.strip()
    if not text:
        return []
    normalized = normalize_key(text)
    exact = [
        plan
        for plan in plans
        if occurrence_key(plan.meeting) == text
        or (normalized is not None and occurrence_key(plan.meeting) == normalized)
    ]
    if exact:
        return exact
    folded = text.casefold()
    return [plan for plan in plans if folded in plan.meeting.title.casefold()]


def match_skips(query: str, skips: list[Skip]) -> list[Skip]:
    text = query.strip()
    if not text:
        return []
    normalized = normalize_key(text)
    exact = [
        skip
        for skip in skips
        if skip.occurrence_key == text or (normalized is not None and skip.occurrence_key == normalized)
    ]
    if exact:
        return exact
    folded = text.casefold()
    return [skip for skip in skips if folded in skip.title.casefold()]
