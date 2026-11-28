"""Odds arithmetic. American odds are integers (e.g. -110, +125)."""
from __future__ import annotations
import math


def american_to_decimal(a: float) -> float:
    a = float(a)
    if a == 0 or (-100 < a < 100):
        raise ValueError(f"invalid American odds {a}")
    return 1 + (a / 100 if a > 0 else 100 / -a)


def implied_prob(a: float) -> float:
    """Raw implied probability (includes the vig)."""
    return 1 / american_to_decimal(a)


def fair_american(p: float) -> float | None:
    """Fair (no-vig) American price for probability p of winning (pushes excluded)."""
    if p is None or not (0 < p < 1):
        return None
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p


def no_vig_pair(a_side: float, a_other: float) -> tuple[float, float, float]:
    """Multiplicative (proportional) de-vig of a two-way market.
    Returns (p_side, p_other, overround)."""
    i, j = implied_prob(a_side), implied_prob(a_other)
    s = i + j
    return i / s, j / s, s - 1


def ev_per_unit(p_win: float, p_push: float, a: float) -> float:
    """Expected profit per 1 unit staked. A push refunds the stake (0 profit)."""
    p_lose = max(0.0, 1.0 - p_win - p_push)
    return p_win * (american_to_decimal(a) - 1) - p_lose


def fair_american_with_push(p_win: float, p_push: float) -> float | None:
    """Break-even American price when pushes refund: uses P(win | no push)."""
    q = 1 - p_push
    if q <= 0:
        return None
    return fair_american(p_win / q)


def mc_se(p: float, n: int) -> float:
    return math.sqrt(max(p * (1 - p), 1e-12) / max(n, 1))


def decimal_to_american(d: float) -> int:
    """Decimal odds (>1) -> American odds (integer). 2.0 -> +100, 1.5 -> -200, 3.25 -> +225."""
    d = float(d)
    if d <= 1:
        raise ValueError(f"invalid decimal odds {d}")
    return int(round((d - 1) * 100)) if d >= 2 else int(round(-100 / (d - 1)))


def wilson_interval(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a Monte Carlo frequency p estimated from n simulations."""
    if n <= 0:
        return 0.0, 1.0
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(max(p * (1 - p), 0.0) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)
