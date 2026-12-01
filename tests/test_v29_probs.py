"""V29: the projection -> Monte Carlo -> P(over/under) -> line -> display chain, on synthetic distributions with known answers."""
import json
import math
import os
from datetime import datetime, timezone

import numpy as np
import pytest

from nba_platform.odds.evaluate import build
from nba_platform.odds.value import beta_calibrate, dist_probs, side_probs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAL = json.load(open(os.path.join(ROOT, "models", "calibration_beta_mkt.json")))
NOW = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)


def uniform(lo, hi, n_each=100):
    return lo, [n_each] * (hi - lo + 1)


def test_dist_probs_exact_half_and_integer_lines():
    lo, c = uniform(0, 9)                     # P(X=k) = 0.1, k = 0..9
    d = dist_probs(lo, c, 4.5)
    assert d["over"] == pytest.approx(0.5) and d["under"] == pytest.approx(0.5) and d["push"] == 0
    d = dist_probs(lo, c, 4)
    assert d["over"] == pytest.approx(0.5) and d["under"] == pytest.approx(0.4) and d["push"] == pytest.approx(0.1)
    assert d["over"] + d["under"] + d["push"] == pytest.approx(1)


def test_side_probs_over_under_not_inverted():
    dists = {"PTS": (20, [0] * 5 + [100] * 5)}       # all mass on 25..29
    assert side_probs("PTS", "over", 22.5, dists)["win"] == pytest.approx(1.0)
    assert side_probs("PTS", "under", 22.5, dists)["win"] == pytest.approx(0.0)
    assert side_probs("PTS", "over", 31.5, dists)["win"] == pytest.approx(0.0)


def test_skewed_distribution_mean_above_line_can_favour_under():
    """Right-skewed points: mean > median. With the line AT the mean, P(over) < 0.5 is correct maths, not a bug."""
    rng = np.random.default_rng(0)
    x = rng.gamma(4.0, 5.0, 200_000).round().astype(int)       # mean 20, median ~18.4
    lo = int(x.min()); c = np.bincount(x - lo).tolist()
    mean, line = x.mean(), math.floor(x.mean()) + 0.5
    p = dist_probs(lo, c, line)
    assert np.median(x) < mean
    assert p["over"] < 0.5 and p["over"] == pytest.approx(np.mean(x > line), abs=1e-12)


def test_mean_and_percentiles_from_the_same_counts():
    rng = np.random.default_rng(1)
    x = rng.poisson(7, 10_000)
    lo = int(x.min()); c = np.bincount(x - lo)
    v = lo + np.arange(len(c))
    assert (c * v).sum() / c.sum() == pytest.approx(x.mean())
    cdf = np.cumsum(c) / c.sum()
    assert v[np.searchsorted(cdf, 0.5)] == np.percentile(x, 50, method="inverted_cdf")


def _q(side, line, price):
    return {"provider": "SYN", "book": "b", "kind": "PLAYER", "market": "PTS", "team_side": None, "player_id": "P1", "side": side,
            "line": line, "price": price, "captured_at": "2026-12-01T19:50:00+00:00", "match_status": "MATCHED"}


def test_build_calibrates_once_and_sides_are_complements():
    lo, c = uniform(10, 29)                  # symmetric around 19.5
    rows = build([_q("over", 19.5, -110), _q("under", 19.5, -110)], None, {"P1": {"PTS": (lo, c)}}, CAL, {}, NOW,
                 True, set(), False, {"P1": "X"}, {"P1"})
    o = next(r for r in rows if r["side"] == "over"); u = next(r for r in rows if r["side"] == "under")
    assert o["p_model_raw"] == pytest.approx(0.5) and u["p_model_raw"] == pytest.approx(0.5)
    co = beta_calibrate(CAL, "PTS", 0.5, 19.5)
    assert o["p_model"] == pytest.approx(co, abs=1e-4)             # calibrated exactly once
    assert o["p_model"] + u["p_model"] == pytest.approx(1, abs=1e-4)


def test_integer_line_keeps_push_and_skips_calibration():
    lo, c = uniform(10, 29)
    rows = build([_q("over", 20, -110), _q("under", 20, -110)], None, {"P1": {"PTS": (lo, c)}}, CAL, {}, NOW,
                 True, set(), False, {"P1": "X"}, {"P1"})
    o = next(r for r in rows if r["side"] == "over")
    assert o["p_push"] == pytest.approx(0.05) and o["p_model_calibrated"] is None
    assert o["p_model"] == pytest.approx(0.45)


def test_player_not_in_snapshot_is_rejected():
    lo, c = uniform(10, 29)
    rows = build([_q("over", 19.5, -110), _q("under", 19.5, -110)], None, {"P1": {"PTS": (lo, c)}}, CAL, {}, NOW,
                 True, set(), False, {}, {"P2"})
    assert all(r["blockers"] == ["PLAYER_NOT_IN_GAME"] for r in rows)


def test_calibration_shift_at_one_half_is_small():
    """BETA_MKT at q=0.5 for PTS: documents the size of the shift toward Under (about 1 point of probability)."""
    v = beta_calibrate(CAL, "PTS", 0.5, 19.5)
    assert 0.48 < v < 0.5


def test_usage_challenger_is_shadow_only_and_keeps_champion_fingerprint():
    import re
    from nba_platform.sim.rates import RatesConfig
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert re.search(r'"STACK_V14_USAGE": \{"k_use": 50\.0, "hl_use_games": 20\.0\}', src)
    assert RatesConfig().digest() == RatesConfig(hl_use_games=0.0).digest()          # Champion untouched
    assert RatesConfig(k_use=50.0, hl_use_games=20.0).digest() != RatesConfig().digest()
