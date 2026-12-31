"""Prop distributions given that the player PLAYS (V56).

Every simulation where the player does not enter the game contributes a 0 to all of his markets, so the stored counts
describe "his box line, 0 if he sits". A sportsbook voids a player prop when the player does not play: the quantity a
line is about is the distribution GIVEN that he plays. The frozen snapshot stores both the counts and P(DNP) of the same
simulations (P(DNP) = share of simulations with 0 minutes), so the conditional distribution is exact: remove those
simulations from the zero bin. No parameter is fitted and nothing stored is changed; it is applied when a V18-B snapshot
is read for display and for the probability of a line.

Validation on frozen pregame snapshots (docs/FASE_V56.md), players who played, pseudo-line = median of his last 10 + 0.5:
V18-B December 155 games log loss -0.0139 [-0.0200, -0.0084]; Champion November 120 games -0.0056 [-0.0102, -0.0012]."""
from __future__ import annotations

import numpy as np

MIN_PLAYED_SIMS = 500        # fewer simulations with the player on court: too noisy, the stored distribution is kept


def given_played(lo: int, counts, p_dnp: float | None) -> list[int]:
    """Counts without the simulations in which the player did not play (unchanged when he always / never plays)."""
    c = [int(x) for x in counts]
    n = sum(c)
    k = int(round((p_dnp or 0.0) * n))
    if lo > 0 or k <= 0 or n - k < MIN_PLAYED_SIMS or -lo >= len(c):
        return c
    if c[-lo] < k:                 # cannot happen with counts and P(DNP) of the same simulations: leave untouched
        return c
    c[-lo] -= k
    return c


def summary(lo: int, counts) -> dict:
    """mean, median, quantiles, sd and the fair half line of an integer distribution (same definitions as the snapshot)."""
    c = np.asarray(counts, dtype=np.int64)
    x = np.repeat(np.arange(len(c)) + lo, c)
    q = np.percentile(x, [10, 25, 50, 75, 90])
    fair = np.floor(q[2]) + 0.5
    return {"mean": float(x.mean()), "sd": float(x.std()), "p10": float(q[0]), "p25": float(q[1]), "median": float(q[2]),
            "p75": float(q[3]), "p90": float(q[4]), "fair_line": float(fair), "p_over": float(np.mean(x > fair))}
