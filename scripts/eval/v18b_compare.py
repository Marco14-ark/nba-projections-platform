"""V51 prospective test of STACK_V18B_ROLE (V18 with the league prior kept for the 3-point share) vs V14, the main
experimental model. Read-only; aggregates only. Independent of the V18 test (scripts/eval/v18_compare.py, unchanged).

Pre-registered (2026-12-10, before the shadow produced any snapshot; same criteria as V18 so both are judged alike):
  sample   NBA games dated from the shadow's first snapshot on, whose tip has passed and whose final box is known; each
           model scored on its OWN last snapshot created before tip; players who played and are projected by both.
           The walk-forward games used to select it (2026-11-01..12-08 and the 2025-26 holdout) can never enter.
  success  with >= 30 NBA games:
             PTS and PRA mean |error| difference (V18-B - V14): game-clustered 95% CI upper bound < 0, AND
             FGA, FTA, 3PA, REB, AST and MIN mean |error| difference: CI upper bound <= +0.02, AND
             game total mean |error| difference: CI upper bound <= +0.25 points.
           Fewer games -> PENDING. Nothing is promoted automatically (a MEETS_CRITERIA result needs the owner's approval).
  Walk-forward evidence that motivated it (full Monte Carlo, scripts/research/v51_full_mc.py): exploratory 254 games
  PTS MAE -0.0287 [-0.0358, -0.0218], 3PA -0.0037 [-0.0050, -0.0025]; 2025-26 holdout 209 games PTS -0.0173
  [-0.0265, -0.0080], 3PA -0.0006 [-0.0019, +0.0008].
  python scripts/eval/v18b_compare.py OUT.json"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import v18_compare as V  # noqa: E402

SHADOW = "STACK_V18B_ROLE"


def compare(D=V.D):
    prev, V.SHADOW = V.SHADOW, SHADOW  # same scorer, this shadow's own database and snapshots
    try:
        out = V.compare(D)
    finally:
        V.SHADOW = prev
    out["shadow"] = SHADOW
    out["rule"] = __doc__.split("\n\n")[1].strip()
    return out


if __name__ == "__main__":
    res = compare()
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    json.dump(res, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps({k: res.get(k) for k in ("status", "games", "games_needed")}))
