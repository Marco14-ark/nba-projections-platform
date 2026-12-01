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


def test_settlement_rows_keep_snapshot_and_quote_and_counts_are_not_bets(tmp_path, monkeypatch):
    g1, g2 = _setup(tmp_path)
    _run(tmp_path, monkeypatch, [_ev("e2", "Los Angeles Lakers", "Golden State Warriors", g2["tip"], 110, 106)])
    E = sqlite3.connect(tmp_path / "odds" / "pregame_evals.db")
    E.execute("""CREATE TABLE evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT, team_side TEXT, player_id TEXT,
                 side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT, snapshot_id TEXT, snapshot_created_at TEXT, p_model REAL,
                 p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT, recorded_at TEXT)""")
    tip = g2["tip"].isoformat()
    rows = [("GAME", "SPREAD", "", "home", -4.0, "dk"), ("GAME", "SPREAD", "", "away", 4.0, "dk"), ("GAME", "ML", "", "away", None, "fd"),
            ("GAME", "TEAM_TOTAL", "away", "under", 106.0, "dk"), ("GAME", "TOTAL", "", "over", 216.0, "fd")]
    for kind, mk, ts, side, line, book in rows:
        for k, cap in enumerate(((g2["tip"] - timedelta(hours=3)).isoformat(), (g2["tip"] - timedelta(minutes=20)).isoformat())):
            E.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("G_NEW", tip, "the_odds_api", book, kind, mk, ts, "", side, line, -110 - 5 * k, -110, cap, f"SNAP{k}", "t", .5, 0, .5,
                       "VALID", '["D_STALE_QUOTE"]', "t"))
    E.commit()
    spec = importlib.util.spec_from_file_location("spe3", os.path.join(ROOT, "scripts", "odds", "settle_pregame_evals.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    assert m.settle(str(tmp_path)) == (5, 0)
    S = sqlite3.connect(tmp_path / "odds" / "pregame_settled.db"); S.row_factory = sqlite3.Row
    got = {(r["market"], r["side"]): dict(r) for r in S.execute("SELECT * FROM settled")}
    assert got[("SPREAD", "home")]["outcome"] == "push" and got[("SPREAD", "away")]["outcome"] == "push"     # 110-106 = 4
    assert got[("ML", "away")]["outcome"] == "loss" and got[("TOTAL", "over")]["outcome"] == "push"
    assert got[("TEAM_TOTAL", "under")]["outcome"] == "push"
    r = got[("SPREAD", "home")]
    assert r["snapshot_id"] == "SNAP0" and r["price"] == -110 and r["closing_price"] == -115 and "D_STALE_QUOTE" in r["decision_codes"]
    s = m.summarize(str(tmp_path))
    assert s["counts"]["quote_sides_settled"] == 5 and s["counts"]["unique_props_or_game_markets"] == 4 and s["counts"]["by_outcome"]["push"] == 4


def test_credit_ledger_uses_reported_costs_by_type(tmp_path, monkeypatch):
    os.makedirs(tmp_path / "odds"); os.makedirs(tmp_path / "live")
    from nba_platform.odds.store import OddsStore
    from nba_platform.odds.providers import FetchResult
    st = OddsStore(str(tmp_path / "odds" / "odds.db"))
    f = FetchResult("the_odds_api", "v4/odds", "2026-11-29T10:00:00+00:00", 200, True, None, 11)
    f.headers = {"x-requests-remaining": "389", "x-requests-used": "111", "x-requests-last": "8",
                 "calls": [{"type": "game_lines", "cost": 3, "cost_reported": True}, {"type": "props", "cost": 8, "cost_reported": True}]}
    st.record(f, [], [])
    g = FetchResult("the_odds_api", "v4/scores", "2026-11-29T11:00:00+00:00", 200, True, None, 2)
    g.headers = {"x-requests-remaining": "387", "x-requests-used": "113", "calls": [{"type": "scores", "cost": 2, "cost_reported": True}]}
    st.record(g, [], [])
    spec = importlib.util.spec_from_file_location("cr", os.path.join(ROOT, "scripts", "odds", "credits_report.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    r = m.report(str(tmp_path), datetime(2026, 11, 29, 12, tzinfo=timezone.utc))
    assert r["consumed"]["by_type"] == {"game_lines": 3, "props": 8, "scores": 2} and r["consumed"]["total"] == 13
    assert r["provider_reported"]["remaining"] == 387 and r["reservations"]["results_reserve"] == 0


def test_one_call_waits_for_the_whole_night_and_retries_games_a_previous_call_missed(tmp_path, monkeypatch):
    """V26: no call until the LAST game of the night is over; a game that was not over at the previous call (the
    2026-11-30 case) is retried without waiting 12 hours. Times are relative to the real clock (the fetch log is)."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    d = tmp_path / "d"
    os.makedirs(d / "live"); os.makedirs(d / "s2627"); os.makedirs(d / "odds")
    with gzip.open(d / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write("")
    s = Store(str(d / "live" / "prospective.db"))
    early, late = now - timedelta(hours=5), now - timedelta(hours=3)
    for gid, tip, h, a in (("G_EARLY", early, LAL, GSW), ("G_LATE", late, BOS, MIA)):
        s.upsert_game({"game_id": gid, "season": "2026-27", "game_date_et": "2026-12-01", "tip_utc": tip.isoformat(),
                       "home_team_id": h, "away_team_id": a, "status": 1})
    s.commit()
    st, calls = _run(d, monkeypatch, [], now=now)
    assert st["state"] == "WAIT_GAMES_OVER" and calls == []                    # G_EARLY ready, G_LATE (same night) not over
    # the old rule had already called while G_LATE was being played: emulate that call (recorded now)
    st, calls = _run(d, monkeypatch, [_ev("e1", "Los Angeles Lakers", "Golden State Warriors", early, 112, 108)],
                     now=late + timedelta(hours=3, minutes=40))
    assert len(calls) == 1 and st["accepted"] == ["G_EARLY"]
    s.x("UPDATE games SET tip_utc=? WHERE game_id='G_LATE'", ((now - timedelta(hours=1)).isoformat(),))   # it was not over at that call
    s.commit()
    st, calls = _run(d, monkeypatch, [_ev("e2", "Boston Celtics", "Miami Heat", now - timedelta(hours=1), 100, 98)],
                     now=now + timedelta(hours=3))
    assert len(calls) == 1 and st["accepted"] == ["G_LATE"]                   # within 12 h of the last call, but it was missed
