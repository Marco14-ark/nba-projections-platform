"""Projection Reliability Engine + pregame quote settlement (synthetic data only)."""
import gzip
import importlib.util
import json
import os
import sqlite3

from nba_platform.reliability import engine as R

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_s = importlib.util.spec_from_file_location("spe", os.path.join(ROOT, "scripts", "odds", "settle_pregame_evals.py"))
SPE = importlib.util.module_from_spec(_s)
_s.loader.exec_module(SPE)

PLAYER = {"p_dnp": 0.02, "rotation": "MAIN", "markets": {"PTS": {"mean": 20}, "REB": {"mean": 6}, "AST": {"mean": 4}, "PRA": {"mean": 30}},
          "dist": {"PTS": 1, "REB": 1, "AST": 1, "PRA": 1}}


def test_states():
    assert R.state_of([]) == "VALID"
    g = R.game_codes({"reasons": []}, {"quality": "COMPLETE", "data_state": "FULL"}, "OK", True)
    assert R.state_of(R.prop_codes(g, PLAYER, "PTS", None, None)) == "VALID"
    # player ruled out after the snapshot -> BLOCKED; injury news not incorporated -> BLOCKED
    assert R.state_of(R.prop_codes(g, PLAYER, "PTS", "OUT", None)) == "BLOCKED"
    gi = R.game_codes({"reasons": ["INJURY_AFTER_SNAPSHOT:X:OUT"]}, {}, "OK", True)
    assert "A_INJURY_NOT_INCORPORATED" in gi and R.state_of(gi) == "BLOCKED"
    # recent trade / roster conflict for this player only
    assert R.prop_codes(g, PLAYER, "PTS", "ROSTER_UNCERTAIN", None) == ["B_ROSTER_CONFLICT"]
    # conditional scenario / official doubtful designation / incomplete stats -> CAUTION
    assert R.state_of(R.game_codes({"reasons": ["CONDITIONAL"]}, {}, "OK", True)) == "CAUTION"
    assert R.state_of(R.prop_codes(g, PLAYER, "PTS", None, None, own_status="QUESTIONABLE")) == "CAUTION"
    assert R.state_of(R.game_codes({"reasons": []}, {"missing_games": {"ORL": 1}}, [], True)) == "CAUTION"
    # incomplete snapshot (no distribution) -> CAUTION; inconsistent combo -> BLOCKED; no snapshot -> BLOCKED
    assert "C_NO_DISTRIBUTION" in R.prop_codes(g, PLAYER, "3PM", None, None)
    bad = {**PLAYER, "markets": {**PLAYER["markets"], "PRA": {"mean": 40}}}
    assert R.state_of(R.prop_codes(g, bad, "PRA", None, None)) == "BLOCKED"
    assert R.state_of(R.game_codes(None, None, None, False)) == "BLOCKED"


def test_market_axis_is_separate_from_data():
    g = R.game_codes({"reasons": []}, {}, [], True)
    stale = R.prop_codes(g, PLAYER, "PTS", None, {"codes": ["D_STALE_QUOTE", "D_MIXED_CAPTURE"]})
    assert R.state_of(stale) == "VALID"                       # an old quote never makes the projection's data invalid ...
    assert R.market_state({"codes": ["D_STALE_QUOTE"]}) == "STALE"   # ... it makes the MARKET not current
    assert R.market_state({"codes": []}) == "VALID" and R.market_state(None) == "NO_MARKET_DATA"
    assert R.market_state({"codes": ["D_QUOTE_REJECTED"]}) == "NO_MARKET_DATA"


def test_uncertainty_is_kept_but_not_a_defect():
    p = {**PLAYER, "p_dnp": 0.4, "rotation": "SECONDARY"}
    g = R.game_codes({"reasons": []}, {}, [], True)
    assert R.state_of(R.prop_codes(g, p, "PTS", None, None)) == "VALID"
    u = R.prop_uncertainty(p, None, False, [])
    assert {"U_LINEUP_EXPECTED", "U_LOW_MINUTES", "U_ROTATION_RISK"} <= set(u)
    # an official doubtful designation is NOT rotation uncertainty: it is a CAUTION data code
    assert "U_ROTATION_RISK" not in R.prop_uncertainty(p, "DOUBTFUL", True, [])
    assert "B_DOUBTFUL_PARTICIPATION" in R.prop_codes(g, p, "PTS", None, None, own_status="DOUBTFUL")


def test_snapshot_flags_judged_with_current_knowledge():
    from datetime import datetime, timezone
    tip = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)              # Nov 30, 7 p.m. ET
    due = {1: R.injury_report_due(tip, False), 2: R.injury_report_due(tip, True)}
    assert due[1].isoformat().startswith("2026-11-29T20:00") and due[2].isoformat().startswith("2026-11-30T13:30")
    flags = ["NO_OFFICIAL_INJURY_REPORT:1", "INJURY_REPORT_NOT_SUBMITTED:2", "UNCERTAIN_NOT_ENUMERATED:P9"]
    early = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
    out = R.classify_flags(flags, {1: None, 2: {"submitted": 0}}, due, early, {"P9": 2})
    assert out["game"] == [] and "U_INJURY_REPORT_NOT_DUE" in out["uncertainty"] and out["team"] == {2: ["C_SCENARIO_APPROX"]}
    late = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)
    out = R.classify_flags(flags, {1: {"submitted": 1}, 2: {"submitted": 0}}, due, late, {})
    assert out["game"].count("C_INJURY_REPORT_MISSING") == 1          # team 1 submitted later -> resolved; team 2 still missing
    assert "C_SCENARIO_APPROX" in out["game"]                          # unknown team -> whole game
    assert R.classify_flags(["CONFIRMED_STARTER_NOW_OUT:P1"], {}, {}, late, {})["game"] == ["C_PARTIAL_DATA"]
    # specific stale inputs replace the old blanket "degraded mode" code
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    g = R.game_codes({"reasons": []}, {"schedule_captured_at": "2026-11-28T20:49:13Z"}, [], True, now, "2026-11-20T00:00:00Z")
    assert {"A_SCHEDULE_STALE", "A_ROSTER_STALE"} <= set(g)


def test_model_evidence_rule():
    from nba_platform.reliability import model_evidence as ME
    from nba_platform.odds.pricing import no_vig_pair
    import numpy as np
    rng = np.random.default_rng(1)
    rows = []
    for gi in range(40):
        for j in range(10):
            p = float(rng.uniform(.3, .7)); y = rng.random() < p
            rows.append({"game_id": f"G{gi}", "player_id": f"P{j}", "team_side": "", "market": "PTS", "side": "over",
                         "decision_captured_at": "t", "outcome": "win" if y else "loss", "price": -110, "price_other": -110,
                         "p_model": p, "p_push": 0.0})
    small = ME.by_market(rows[:50], no_vig_pair)["PTS"]
    assert small["status"] == "INSUFFICIENT_DATA"
    full = ME.by_market(rows, no_vig_pair)["PTS"]
    assert full["n"] == 400 and full["status"] in ("VALIDATED", "NOT_VALIDATED") and "ece_ci95" in full
    # duplicates of the same prop from another book are not extra evidence
    dup = rows + [{**r, "decision_captured_at": "u"} for r in rows]
    assert ME.by_market(dup, no_vig_pair)["PTS"]["n"] == 400


def _evals(d, rows):
    os.makedirs(d / "odds", exist_ok=True)
    E = sqlite3.connect(d / "odds" / "pregame_evals.db")
    E.execute("""CREATE TABLE evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT, team_side TEXT, player_id TEXT,
                 side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT, snapshot_id TEXT, snapshot_created_at TEXT, p_model REAL,
                 p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT, recorded_at TEXT)""")
    for r in rows:
        E.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
    E.commit()


def _box(d, gid, players):
    os.makedirs(d / "s2627", exist_ok=True)
    box = {"gameId": gid, "gameStatus": 3, "homeTeam": {"score": 110, "players": players}, "awayTeam": {"score": 100, "players": []}}
    with gzip.open(d / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write(json.dumps({"gameId": gid, "box": box}) + "\n")


def _row(pid, side, line, cap, price=-110, mk="PTS", gid="G1", kind="PLAYER", ts=""):
    return (gid, "2026-11-30T00:00:00+00:00", "the_odds_api", "dk", kind, mk, ts, pid, side, line, price, -110, cap, "S1", "t", 0.55, 0.0, 0.45, "VALID", "[]", "t")


def test_settlement_rules(tmp_path):
    _evals(tmp_path, [_row("P1", "over", 20.5, "2026-11-29T20:00:00+00:00"), _row("P1", "over", 21.5, "2026-11-29T23:00:00+00:00", -120),   # decision + closing
                      _row("P2", "over", 10.0, "2026-11-29T20:00:00+00:00"),                                                              # push
                      _row("P3", "under", 8.5, "2026-11-29T20:00:00+00:00"),                                                              # DNP -> void
                      _row("P1", "under", 20.5, "2026-11-30T00:05:00+00:00"),                                                             # after tip: ignored
                      _row("", "home", -4.5, "2026-11-29T20:00:00+00:00", mk="SPREAD", kind="GAME"),
                      _row("P9", "over", 5.5, "2026-11-29T20:00:00+00:00", gid="G2")])                                                     # box pending
    _box(tmp_path, "G1", [{"personId": 1, "played": "1", "statistics": {"points": 25}}, {"personId": 2, "played": "1", "statistics": {"points": 10}},
                          {"personId": 3, "played": "0", "statistics": {}}])
    for pid in ("P1", "P2", "P3"):
        pass
    added, pending = SPE.settle(str(tmp_path))
    assert added == 4 and pending == 1
    S = sqlite3.connect(tmp_path / "odds" / "pregame_settled.db")
    got = {(r[0], r[1]): (r[2], r[3], r[4]) for r in S.execute("SELECT player_id, side, outcome, line, closing_line FROM settled")}
    assert got[("P1", "over")] == ("win", 20.5, 21.5)            # first pre-tip capture decides, last pre-tip is closing
    assert got[("P2", "over")][0] == "push" and got[("P3", "under")][0] == "void" and got[("", "home")][0] == "win"
    assert ("P1", "under") not in got                             # captured after tip: never a pregame decision
    assert SPE.settle(str(tmp_path)) == (0, 1)                    # idempotent, no duplicates
    s = SPE.summarize(str(tmp_path))
    assert s["n_total"] == 4 and s["voids"] == 1 and s["pushes"] == 1 and "PROPS:over" in s["by_side"]
