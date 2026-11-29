"""The Odds API final scores: one call per night, verification vs official boxes, game markets only. SYNTHETIC data."""
import gzip
import importlib.util
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from nba_platform.db.store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
LAL, GSW, BOS, MIA = 1610612747, 1610612744, 1610612738, 1610612748


class _Resp:
    def __init__(self, body, code=200):
        self.status_code, self._b, self.content = code, body, json.dumps(body).encode()
        self.headers = {"x-requests-last": "2", "x-requests-remaining": "400"}

    def json(self):
        return self._b


def _setup(d):
    os.makedirs(d / "live"); os.makedirs(d / "s2627"); os.makedirs(d / "odds")
    s = Store(str(d / "live" / "prospective.db"))
    g1 = {"game_id": "G_OFF", "tip": NOW - timedelta(hours=40), "h": BOS, "a": MIA}      # has an official box
    g2 = {"game_id": "G_NEW", "tip": NOW - timedelta(hours=10), "h": LAL, "a": GSW}      # pending
    for g in (g1, g2):
        s.upsert_game({"game_id": g["game_id"], "season": "2026-27", "game_date_et": g["tip"].date().isoformat(),
                       "tip_utc": g["tip"].isoformat(), "home_team_id": g["h"], "away_team_id": g["a"], "status": 1})
    s.commit()
    box = {"gameId": "G_OFF", "gameStatus": 3, "homeTeam": {"teamId": BOS, "score": 110, "players": []},
           "awayTeam": {"teamId": MIA, "score": 101, "players": []}}
    with gzip.open(d / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write(json.dumps({"gameId": "G_OFF", "box": box}) + "\n")
    return g1, g2


def _ev(eid, home, away, tip, hs, as_, completed=True):
    return {"id": eid, "home_team": home, "away_team": away, "commence_time": tip.isoformat().replace("+00:00", "Z"), "completed": completed,
            "scores": [{"name": home, "score": str(hs)}, {"name": away, "score": str(as_)}], "last_update": "x"}


def _run(d, monkeypatch, body, now=NOW):
    monkeypatch.setenv("NBA_DATA_DIR", str(d)); monkeypatch.setenv("SCORES_NOW", now.isoformat())
    monkeypatch.setenv("ODDS_API_KEY", "synthetic"); monkeypatch.setenv("ODDS_STATE_KEY", "synthetic")
    calls = []
    import requests

    def get(url, params=None, headers=None, timeout=None):
        calls.append((url, params))
        return _Resp(body)
    monkeypatch.setattr(requests, "get", get)
    spec = importlib.util.spec_from_file_location("sc", os.path.join(ROOT, "scripts", "odds", "scores_cycle.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.main()
    return json.load(open(d / "odds" / "scores_status.json")), calls


def test_one_call_accepts_verified_scores_and_never_duplicates(tmp_path, monkeypatch):
    g1, g2 = _setup(tmp_path)
    body = [_ev("e1", "Boston Celtics", "Miami Heat", g1["tip"], 110, 101), _ev("e2", "Los Angeles Lakers", "Golden State Warriors", g2["tip"], 118, 112),
            _ev("e3", "Los Angeles Lakers", "Golden State Warriors", NOW + timedelta(hours=30), 0, 0, completed=False)]
    st, calls = _run(tmp_path, monkeypatch, body)
    assert st["state"] == "OK" and st["accepted"] == ["G_NEW"] and st["verification"]["status"] == "VERIFIED"
    assert calls[0][1]["daysFrom"] == 3 and len(calls) == 1
    st2, calls2 = _run(tmp_path, monkeypatch, body, NOW + timedelta(hours=1))
    assert st2["state"] == "NOTHING_TO_DO" and calls2 == []                       # nothing pending: no credits spent
    from nba_platform.results.finals import final_scores
    fs = final_scores(str(tmp_path))
    assert fs["G_NEW"] == {"home": 118, "away": 112, "source": fs["G_NEW"]["source"], "has_box": False} and fs["G_OFF"]["has_box"]
    # the scores call is not an odds capture: it does not move the odds schedule
    from nba_platform.odds.store import OddsStore
    assert OddsStore(str(tmp_path / "odds" / "odds.db")).last_fetch("the_odds_api") is None


def test_waits_until_games_are_over_and_respects_gap(tmp_path, monkeypatch):
    g1, g2 = _setup(tmp_path)
    st, calls = _run(tmp_path, monkeypatch, [], g2["tip"] + timedelta(hours=3.6))
    assert st["state"] == "OK" and len(calls) == 1                               # first call of the night
    st, calls = _run(tmp_path, monkeypatch, [], g2["tip"] + timedelta(hours=6))
    assert st["state"] == "WAIT" and calls == []                                 # < 12 h since the last scores call


def test_score_disagreeing_with_official_box_disables_the_source(tmp_path, monkeypatch):
    g1, g2 = _setup(tmp_path)
    body = [_ev("e1", "Boston Celtics", "Miami Heat", g1["tip"], 111, 101), _ev("e2", "Los Angeles Lakers", "Golden State Warriors", g2["tip"], 118, 112)]
    st, _ = _run(tmp_path, monkeypatch, body)
    assert st["verification"]["status"] == "FAILED"
    from nba_platform.results.finals import final_scores
    assert "G_NEW" not in final_scores(str(tmp_path))                           # nothing from a failed source is used


def test_pregame_game_markets_settle_from_score_but_props_wait(tmp_path, monkeypatch):
    g1, g2 = _setup(tmp_path)
    _run(tmp_path, monkeypatch, [_ev("e2", "Los Angeles Lakers", "Golden State Warriors", g2["tip"], 118, 112)])
    E = sqlite3.connect(tmp_path / "odds" / "pregame_evals.db")
    E.execute("""CREATE TABLE evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT, team_side TEXT, player_id TEXT,
                 side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT, snapshot_id TEXT, snapshot_created_at TEXT, p_model REAL,
                 p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT, recorded_at TEXT)""")
    tip = g2["tip"].isoformat(); cap = (g2["tip"] - timedelta(hours=1)).isoformat()
    for kind, mk, ts, pid, side, line in (("GAME", "TOTAL", "", "", "over", 225.5), ("GAME", "SPREAD", "", "", "home", -3.5),
                                          ("PLAYER", "PTS", "", "P1", "over", 25.5)):
        E.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("G_NEW", tip, "the_odds_api", "dk", kind, mk, ts, pid, side, line, -110, -110, cap, "S", "t", .5, 0, .5, "VALID", "[]", "t"))
    E.commit()
    spec = importlib.util.spec_from_file_location("spe2", os.path.join(ROOT, "scripts", "odds", "settle_pregame_evals.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    added, pending = m.settle(str(tmp_path))
    assert (added, pending) == (2, 1)
    S = sqlite3.connect(tmp_path / "odds" / "pregame_settled.db")
    got = {r[0]: (r[1], r[2]) for r in S.execute("SELECT market, outcome, source FROM settled")}
    assert got["TOTAL"][0] == "win" and got["SPREAD"][0] == "win" and "Odds API" in got["TOTAL"][1]
