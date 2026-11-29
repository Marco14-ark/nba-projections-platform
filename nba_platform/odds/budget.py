"""Free-plan budgeting. The monthly allowance (minus a safety reserve) is spread evenly over the
remaining days of the month; a fetch is allowed only if its estimated cost fits today's share."""
from __future__ import annotations
import calendar
from datetime import datetime


def allowance(limit: int, used_month: int, used_today: int, now: datetime, reserve: float = 0.10) -> dict:
    eff = int(limit * (1 - reserve))
    days_in = calendar.monthrange(now.year, now.month)[1]
    days_left = days_in - now.day + 1
    before_today = used_month - used_today
    daily = max(0, (eff - before_today)) / days_left
    return {"limit": limit, "effective_limit": eff, "used_month": used_month, "used_today": used_today,
            "days_left": days_left, "daily_share": daily, "remaining_today": max(0.0, daily - used_today),
            "remaining_month": max(0, eff - used_month)}


def can_spend(a: dict, cost: int) -> bool:
    return cost > 0 and cost <= a["remaining_today"] and cost <= a["remaining_month"]


def rolling_allowance(limit: int, used_window: int, used_today: int, window_days: int, reserve: float = 0.10) -> dict:
    """Rolling quota (e.g. N objects per 30 days): spend at most 1/window_days of the effective limit per day,
    and never more than what is left in the trailing window."""
    eff = int(limit * (1 - reserve))
    daily = eff / window_days
    return {"limit": limit, "effective_limit": eff, "window_days": window_days, "used_window": used_window,
            "used_today": used_today, "daily_share": daily, "remaining_today": max(0.0, daily - used_today),
            "remaining_month": max(0, eff - used_window)}


def results_reserve(game_days_left: int, cost_per_day: int = 2) -> int:
    """Credits kept aside for the nightly final-scores call (one per remaining game day of the month)."""
    return max(0, int(game_days_left)) * cost_per_day
