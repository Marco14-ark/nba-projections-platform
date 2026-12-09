"""V48: the snapshot integrity guard flags every class of broken snapshot, and the walk-forward experiments never use
the game being corrected (or later games)."""
import importlib.util
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("v48i", os.path.join(ROOT, "scripts", "eval", "v48_integrity.py"))
I = importlib.util.module_from_spec(spec); spec.loader.exec_module(I)


def _db(path, broken):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE games (game_id TEXT, tip_utc TEXT, home_team_id INT, away_team_id INT);
    CREATE TABLE forecast_snapshots (snapshot_id TEXT, game_id TEXT, created_at TEXT, context TEXT);
    CREATE TABLE forecast_publications (snapshot_id TEXT, component TEXT, team_id INT, published_label TEXT);
    CREATE TABLE prop_forecasts (snapshot_id TEXT, player_id TEXT, team_id INT, market TEXT, scenario TEXT, mean REAL, median REAL,
                                 p10 REAL, p90 REAL, minutes_mean REAL, p_dnp REAL);
    CREATE TABLE minutes_forecasts (snapshot_id TEXT, player_id TEXT, team_id INT, scenario TEXT, mean REAL, p_dnp REAL);
    CREATE TABLE game_market_forecasts (snapshot_id TEXT, payload TEXT);
    CREATE TABLE prop_distributions (snapshot_id TEXT, player_id TEXT, scenario TEXT, market TEXT, n INT, lo INT, counts TEXT);""")
    c.execute("INSERT INTO games VALUES ('G1','2030-01-01T00:00:00+00:00',1,2)")
    created = "2030-01-01T00:05:00+00:00" if broken else "2029-12-31T23:30:00+00:00"
    ctx = {"statuses": {"home": {"P3": "OUT"} if broken else {}, "away": {}}}
    c.execute("INSERT INTO forecast_snapshots VALUES ('S1','G1',?,?)", (created, json.dumps(ctx)))
    players = [("P1", 1, 120.0), ("P2", 1, 120.0), ("P4", 2, 120.0), ("P5", 2, 120.0)] + ([("P3", 1, 5.0)] if broken else [])
    for pid, tid, mins in players:
        c.execute("INSERT INTO minutes_forecasts VALUES ('S1',?,?,'BASE',?,0)", (pid, tid, mins))
        for mk, v in (("PTS", 50.0), ("REB", 5.0), ("AST", 3.0), ("PRA", 58.0 if not (broken and pid == "P1") else 61.0)):
            c.execute("INSERT INTO prop_forecasts VALUES ('S1',?,?,?,'BASE',?,?,?,?,?,0)", (pid, tid, mk, v, v, v - 2, v + 2, mins))
    if broken:     # the same player on the other team too
        c.execute("INSERT INTO prop_forecasts VALUES ('S1','P1',2,'PTS','BASE',1,1,0,2,1,0)")
    gm = {"BASE": {"markets": {"projected_home": 100.0 if not broken else 110.0, "projected_away": 100.0, "p_home_win": .5, "p_away_win": .5,
                               "p_overtime": 0.0, "total": {"mean": 200.0}, "margin": {"mean": 0.0 if not broken else 10.0}}}}
    c.execute("INSERT INTO game_market_forecasts VALUES ('S1',?)", (json.dumps(gm),))
    c.commit()


def test_clean_snapshot_has_no_issues(tmp_path):
    p = str(tmp_path / "ok.db"); _db(p, False)
    assert I.audit_db("X", p, "2000")["issues"] == {}


def test_every_broken_class_is_flagged(tmp_path):
    p = str(tmp_path / "bad.db"); _db(p, True)
    iss = I.audit_db("X", p, "2000")["issues"]
    for k in ("POST_TIP", "DUP_PLAYER", "COMBO", "TEAM_POINTS", "TEAM_MINUTES", "GAME_MARKETS", "OUT_PROJECTED"):
        assert k in iss, k


def test_walk_forward_factor_uses_only_earlier_games():
    spec2 = importlib.util.spec_from_file_location("v48e", os.path.join(ROOT, "scripts", "eval", "v48_experiments.py"))
    E = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(E)
    src = open(os.path.join(ROOT, "scripts", "eval", "v48_experiments.py")).read()
    assert 'x["date"] < g["date"]' in src                        # E1 / E2: strictly earlier dates
    assert "x[0] < d" in src                                      # E3: strictly earlier dates
    assert E.PRIMARY_FROM == "2026-12-09" and E.MIN_GAMES == 30   # pre-registration frozen
