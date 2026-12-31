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


def month_pool(limit: int, used_month: int, provider_remaining: int | None, results_reserve: int, days_left: int) -> dict:
    """V57 credits that can still buy pregame lines this month: what is left (the provider's own counter wins when it is lower)
    minus the nightly results calls still to come and a safety margin of one credit per remaining day, at most 5%. The old plan
    kept a fixed 10% until the end, so December finished with 24 paid-for credits it could not use."""
    left = limit - used_month
    if provider_remaining is not None:
        left = min(left, provider_remaining)
    margin = min(int(limit * 0.05), max(1, days_left))
    return {"left": left, "margin": margin, "pool": max(0, left - results_reserve - margin)}


def window_plan(games: list, per_game: float, extras: list, near_min: float = 95, retry_min: float = 15) -> dict:
    """V57 near-tip capture. games: one dict per game not started, soonest first:
      eid, tip_min (minutes to tip), have (markets already captured near tip), spent (credits spent near tip on it),
      tried ({market: minutes since the last check}; absent = never).
    A quote counts as current for 90 minutes. V37 bought lines up to 24 h before tip, so they had expired when the game came
    and nothing was left to renew them. Now a credit is only spent inside the last near_min minutes, once per game and market:
    PTS first, then the extras in order while the game's share lasts. An empty answer is free and is asked again.
    -> {"calls": {eid: [markets]}, "reserved_pts": games of the window still without PTS, "spare": credits}"""
    calls: dict = {}
    near = [g for g in games if g["tip_min"] <= near_min]
    budget = sum(max(0.0, per_game - g.get("spent", 0)) for g in near)
    # rounding up a share of 1.6 for one game borrows from later games; the pool is recomputed every cycle, so it evens out
    budget = int(budget + 0.5)
    need = 0
    for i, mk in enumerate(["player_points", *extras]):
        for g in near:
            if mk in g["have"]:
                continue
            need += i == 0
            if i and "player_points" not in g["have"] and "player_points" not in calls.get(g["eid"], []):
                continue                                    # books post PTS first
            if budget < 1 or (g["tried"].get(mk) is not None and g["tried"][mk] < retry_min):
                continue
            calls.setdefault(g["eid"], []).append(mk)
            budget -= 1
    return {"calls": calls, "reserved_pts": need, "spare": budget}
