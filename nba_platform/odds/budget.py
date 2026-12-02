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


def slate_allowance(limit: int, used_month_before_today: int, used_today: int, games_today: int, games_left_month: int,
                    days_left: int, reserve: float = 0.10, min_games_per_day: float = 6.5) -> dict:
    """V32: a calendar-month quota shared in proportion to GAMES, not days (an 11-game slate needs more than a 3-game one).
    games_left_month counts today's slate; it is floored at min_games_per_day x days_left so an incomplete stored
    schedule can never inflate today's share. Today = the ET game day (an evening slate never straddles two budgets)."""
    eff = int(limit * (1 - reserve))
    pool = max(0, eff - used_month_before_today)
    denom = max(float(games_left_month), min_games_per_day * max(1, days_left), float(games_today), 1.0)
    share = pool * games_today / denom
    return {"limit": limit, "effective_limit": eff, "used_month": used_month_before_today + used_today, "used_today": used_today,
            "games_today": games_today, "games_left_month": games_left_month, "per_game": round(pool / denom, 2),
            "daily_share": share, "remaining_today": max(0.0, share - used_today),
            "remaining_month": max(0, eff - used_month_before_today - used_today)}


def day_plan(remaining_today: float, pts_games_left: int, batch: int, lines_done: bool, lines_due: bool,
             n_markets: int, lines_cost: int = 3) -> dict:
    """V32 priority inside today's share: (1) PTS for EVERY game of the slate (credits kept for the games not in this
    batch), (2) one game-lines sweep per ET day (all games, every book, 3 credits), (3) extra player markets for this
    batch in the order given (REB, AST, 3PM, PRA, ...). Returns how many batch games get props, how many markets each,
    and whether to buy game lines now. Never plans beyond remaining_today."""
    keep = max(0, pts_games_left - batch)                     # PTS still owed to later games today
    avail = max(0.0, remaining_today - keep)
    n = min(batch, int(avail))
    spare = avail - n
    buy_lines = False
    if not lines_done:
        if lines_due and spare + 1e-9 >= lines_cost:
            buy_lines, spare = True, spare - lines_cost
        elif spare + 1e-9 >= lines_cost:
            spare -= lines_cost                               # keep the day's single sweep for later
    k = (1 + min(n_markets - 1, int(spare // n))) if n else 0
    left = spare - (k - 1) * n if n else spare
    plus = min(n, int(left + 1e-9)) if n and k < n_markets else 0      # leftover: one more market for the first games
    return {"prop_games": n, "markets": k, "plus_one": plus, "game_lines": buy_lines, "kept_for_later_pts": keep,
            "spare_after": round(left - plus, 2)}
