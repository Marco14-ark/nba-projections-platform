"""V29: STACK_V15_EST_RATES (play-by-play estimated from box scores, shadow only) and the Highlightly FTA backfill."""
import json
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

from nba_platform.sim.pbp_estimate import PBP, estimate_missing
from nba_platform.sim.rates import OpportunityRates, RatesConfig
from tests.synthetic import make_league
from tests.test_sim import add_box_stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
D_ = "2026-12-01"


def _league(cut="2026-11-20"):
    logs, games, *_ = make_league()
    L, G = add_box_stats(logs, games)
    L, G = L[L.game_date_et < D_].copy(), G[G.game_date_et < D_].copy()
    L["source"] = np.where(L.game_date_et >= cut, "verified:highlightly", None)
    L["periods"] = 4
    for c in PBP:
        if c not in L:
            L[c] = np.nan
    L.loc[L.game_date_et >= cut, PBP] = np.nan
    G = G.astype({"home_poss": float, "away_poss": float})
    G.loc[G.game_date_et >= cut, ["home_poss", "away_poss"]] = np.nan
    return L, G


def test_champion_ignores_verified_rows_and_keeps_fingerprint():
    L, G = _league()
    assert RatesConfig().digest() == RatesConfig(pbp_estimate=False).digest()
    assert RatesConfig(pbp_estimate=True).digest() != RatesConfig().digest()
    r = OpportunityRates(L, G, D_)
    assert r.estimated_games == []


def test_estimate_fills_only_verified_rows_and_rates_stay_finite():
    L, G = _league()
    out, g2, ids = estimate_missing(L, G)
    alt = L.source.notna()
    assert ids and set(ids) == set(L.loc[alt, "game_id"])
    pd.testing.assert_frame_equal(out.loc[~alt, PBP], L.loc[~alt, PBP])           # official rows untouched
    played = alt & (L.played == 1)
    assert out.loc[played, "team_poss_on"].notna().all()
    assert g2.loc[g2.game_id.isin(ids), "home_poss"].notna().all()
    r = OpportunityRates(L, G, D_, RatesConfig(pbp_estimate=True))
    assert set(r.estimated_games) == set(ids)
    assert np.isfinite(r.P["use"]).all() and np.isfinite(r.P["oreb"]).all()


def test_game_with_a_missing_stat_is_not_estimated():
    L, G = _league()
    gid = L.loc[L.source.notna(), "game_id"].iloc[0]
    k = L.index[(L.game_id == gid) & (L.played == 1)][0]
    L.loc[k, "fta"] = np.nan                                 # missing, never 0
    _, _, ids = estimate_missing(L, G)
    assert gid not in ids


def _box(fta=None):
    st = {"minutes": "PT30M00.00S", "points": 20, "reboundsTotal": 5, "assists": 4, "threePointersMade": 2,
          "fieldGoalsMade": 7, "fieldGoalsAttempted": 15, "threePointersAttempted": 6}
    if fta is not None:
        st["freeThrowsAttempted"] = fta
    return {"_source": "highlightly", "homeTeam": {"teamId": 1, "score": 100, "players": [{"personId": 1, "played": "1", "statistics": dict(st)}]},
            "awayTeam": {"teamId": 2, "score": 90, "players": []}}


def _row(**kw):
    r = {"player_id": "P1", "played": 1, "minutes": 30.0, "pts": 20, "reb": 5, "ast": 4, "fg3m": 2, "fgm": 7, "fga": 15, "fg3a": 6,
         "fta": 4, "ftm": 4, "tov": 2, "oreb": 1, "dreb": 4, "stl": 1, "blk": 0, "pf": 3, "plus_minus": 5}
    r.update(kw)
    return r


def test_supplement_requires_identical_verified_fields():
    import results_cycle as RC
    sup, why = RC.supplement_from(_box(), [_row()])
    assert why == "ok" and sup["P1"]["freeThrowsAttempted"] == 4 and sup["P1"]["turnovers"] == 2
    assert RC.supplement_from(_box(), [_row(pts=21)])[0] is None          # any verified field differs -> nothing
    assert RC.supplement_from(_box(), [_row(fta=None)])[0] is None        # still missing -> nothing
    sup2, _ = RC.supplement_from(_box(fta=4), [_row()])
    assert "freeThrowsAttempted" not in (sup2 or {}).get("P1", {})              # present fields are never re-supplied


def test_final_boxes_fill_missing_fields_only(tmp_path):
    from nba_platform.results.finals import final_boxes
    (tmp_path / "odds").mkdir()
    c = sqlite3.connect(tmp_path / "odds" / "alt_results.db")
    c.execute("CREATE TABLE alt_boxes (game_id TEXT PRIMARY KEY, provider TEXT, box TEXT, checks TEXT, accepted_at TEXT)")
    c.execute("CREATE TABLE alt_box_supplements (game_id TEXT PRIMARY KEY, provider TEXT, fields TEXT, fetched_at TEXT, checks TEXT, added_at TEXT)")
    c.execute("INSERT INTO alt_boxes VALUES ('G1','highlightly',?,'{}','t')", (json.dumps(_box()),))
    c.execute("INSERT INTO alt_box_supplements VALUES ('G1','highlightly',?,'t','{}','t2')",
              (json.dumps({"P1": {"freeThrowsAttempted": 4, "points": 99}}),))
    c.commit(); c.close()
    st = final_boxes(str(tmp_path))["G1"]["homeTeam"]["players"][0]["statistics"]
    assert st["freeThrowsAttempted"] == 4 and st["points"] == 20                # existing field never overwritten


def test_v15_shadow_is_wired_as_shadow_only():
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert '"STACK_V15_EST_RATES": {"pbp_estimate": True}' in src
    from nba_platform.results.prospective_eval import CHALLENGERS
    assert "STACK_V15_EST_RATES" in CHALLENGERS
