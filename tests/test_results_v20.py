"""V20 keyed results providers (Highlightly, DunkAPI): parsing, identification guards, verification gate, acceptance,
no duplicates, budget. SYNTHETIC payloads shaped like the providers' documentation; no network."""
import gzip
import importlib.util
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from nba_platform.db.store import Store
from nba_platform.sources.results_providers import DunkAPI, Highlightly, _num

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
HOME, AWAY = 1610612747, 1610612744          # LAL, GSW
NAMES = [("P1", "LeBron", "James", "home"), ("P2", "Austin", "Reaves", "home"), ("P3", "Stephen", "Curry", "away"),
         ("P4", "Draymond", "Green", "away")]


def _stat_rows(k):
    """two players per team carrying all 240 minutes is impossible; minutes are scaled to 5 'slots' via 2.5x each."""
    return {"P1": (120, 30 + k, 8, 7, 3, 11, 22, 7), "P2": (120, 20, 4, 5, 2, 8, 16, 6),
            "P3": (120, 28, 5, 6, 5, 9, 20, 11), "P4": (120, 10 + k % 3, 9, 8, 1, 4, 9, 3)}


def _hl_match(mid, k, final=True):
    return {"id": mid, "league": "NBA", "date": (NOW - timedelta(days=1 + k * 0.5)).isoformat().replace("+00:00", "Z"),
            "state": {"description": "Finished" if final else "In progress", "score": {"homeTeam": [], "awayTeam": []}},
            "homeTeam": {"id": 17, "displayName": "Los Angeles Lakers", "abbreviation": "LAL"},
            "awayTeam": {"id": 11, "displayName": "Golden State Warriors", "abbreviation": "GS"}}


def _hl_box(k):
    S = _stat_rows(k)
    labels = ["Total Minutes Played", "Total Points Scored", "Total Rebounds", "Total Assists", "Successful 3PT Field Goals",
              "Successful Field Goals", "Total Field Goals", "Total 3PT Field Goals"]
    team = lambda tid, side: {"team": {"id": tid, "name": "x", "boxScores": [
        {"player": {"id": 1000 + int(p[1:]), "name": f"{fn} {ln}"}, "statistics": [{"name": l, "value": v} for l, v in zip(labels, S[p])]}
        for p, fn, ln, sd in NAMES if sd == side]}}
    return [team(17, "home"), team(11, "away")]


def _official(k, gid):
    S = _stat_rows(k)
    def pl(p, fn, ln):
        m, pts, reb, ast, f3m, fgm, fga, f3a = S[p]
        return {"personId": int(p[1:]), "firstName": fn, "familyName": ln, "played": "1", "starter": "1",
                "statistics": {"minutes": f"PT{m}M00.00S", "points": pts, "reboundsTotal": reb, "assists": ast, "threePointersMade": f3m,
                               "fieldGoalsMade": fgm, "fieldGoalsAttempted": fga, "threePointersAttempted": f3a}}
    hs = sum(S[p][1] for p, *_ , sd in [(n[0], n[1], n[2], n[3]) for n in NAMES] if sd == "home")
    as_ = sum(S[p][1] for p, *_ , sd in [(n[0], n[1], n[2], n[3]) for n in NAMES] if sd == "away")
    return {"gameId": gid, "gameStatus": 3, "gameTimeUTC": "x", "period": 4,
            "homeTeam": {"teamId": HOME, "score": hs, "players": [pl(p, f, l) for p, f, l, sd in NAMES if sd == "home"]},
            "awayTeam": {"teamId": AWAY, "score": as_, "players": [pl(p, f, l) for p, f, l, sd in NAMES if sd == "away"]}}


def test_num_formats():
    assert _num(29) == 29 and _num("29:30") == 29.5 and abs(_num("PT29M30.00S") - 29.5) < 1e-9 and _num("") is None and _num("x") is None


def test_highlightly_parse_and_final():
    m = _hl_match(5, 0)
    m["state"]["score"] = {"homeTeam": [12, 13, 12, 13], "awayTeam": [10, 9, 10, 9]}
    assert Highlightly.parse(m, _hl_box(0))["score_check"] is True
    m["state"]["score"]["homeTeam"][0] = 15
    assert Highlightly.parse(m, _hl_box(0))["score_check"] is False      # box and match score disagree -> never accepted
    p = Highlightly.parse(_hl_match(5, 0), _hl_box(0))
    assert p["final"] and (p["home_pts"], p["away_pts"]) == (50, 38)
    a = next(x for x in p["players"] if x["name"] == "LeBron James")
    assert a["side"] == "home" and a["pts"] == 30 and a["fga"] == 22 and a["fg3a"] == 7 and a["minutes"] == 120 and a["starter"] is None
    assert not Highlightly.is_final(_hl_match(5, 0, final=False))
    assert Highlightly.parse(_hl_match(5, 0), None) is None and Highlightly.parse(_hl_match(5, 0), [{}]) is None


def test_dunkapi_parse():
    full = {"game": {"game_id": "401", "status": "final", "home": {"team_id": "13", "name": "Los Angeles Lakers", "score": 30},
                     "away": {"team_id": "9", "name": "Golden State Warriors", "score": 0}},
            "players": [{"player_id": "1966", "name": "LeBron James", "team_id": "13", "starter": True, "did_not_play": False, "minutes": 38,
                         "pts": 30, "fgm": 11, "fga": 22, "tpm": 3, "tpa": 7, "reb": 8, "ast": 7},
                        {"player_id": "7", "name": "Stephen Curry", "team_id": "9", "starter": False, "did_not_play": True, "minutes": 0, "pts": 0}]}
    p = DunkAPI.parse({}, full)
    assert p["final"] and p["score_check"] and p["players"][0]["starter"] is True and p["players"][1]["dnp"] is True


class _Resp:
    def __init__(self, body, code=200):
        self.status_code, self._b, self.content = code, body, json.dumps(body).encode()

    def json(self):
        return self._b


def _setup(tmp_path, n_verify=10):
    d = tmp_path
    os.makedirs(d / "live"); os.makedirs(d / "s2627"); os.makedirs(d / "odds")
    s = Store(str(d / "live" / "prospective.db"))
    s.conn.execute("PRAGMA foreign_keys=OFF")
    now = NOW.isoformat()
    for pid, fn, ln, _ in NAMES:
        s.x("INSERT INTO players(player_id, nba_person_id, full_name, first_name, last_name, name_key, created_at) VALUES (?,?,?,?,?,?,?)",
            (pid, int(pid[1:]), f"{fn} {ln}", fn, ln, f"{ln.lower()}|{fn.lower()}", now))
    games, arch = [], []
    for k in range(n_verify + 1):                         # k = 0 is the pending game (no official box)
        gid = f"00226000{k:02d}"
        tip = NOW - timedelta(days=1 + k * 0.5)
        s.upsert_game({"game_id": gid, "season": "2026-27", "game_date_et": (tip - timedelta(hours=5)).date().isoformat(), "tip_utc": tip.isoformat(),
                       "home_team_id": HOME, "away_team_id": AWAY, "status": 1 if k == 0 else 3})
        games.append((gid, k))
        if k:
            arch.append(json.dumps({"gameId": gid, "box": _official(k, gid)}))
    s.commit()
    with gzip.open(d / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write("\n".join(arch) + "\n")
    return games


def _load(tmp_path, monkeypatch, bad_game=None, bad_stat=1):
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path)); monkeypatch.setenv("ALT_NOW", NOW.isoformat())
    monkeypatch.setenv("ODDS_STATE_KEY", "synthetic"); monkeypatch.setenv("HIGHLIGHTLY_API_KEY", "synthetic"); monkeypatch.setenv("DUNKAPI_KEY", "")
    spec = importlib.util.spec_from_file_location("rc", os.path.join(ROOT, "scripts", "results_cycle.py"))
    rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
    calls = []

    def get(url, headers=None, params=None, timeout=None):
        calls.append(url)
        assert headers == {"x-rapidapi-key": "synthetic"}
        if url.endswith("/matches"):
            ks = range(0, 25)
            return _Resp({"data": [_hl_match(100 + k, k) for k in ks], "pagination": {"totalCount": 25}})
        k = int(url.rsplit("/", 1)[1]) - 100
        b = _hl_box(k)
        if k == bad_game or (isinstance(bad_game, (set, tuple)) and k in bad_game):
            b[0]["team"]["boxScores"][0]["statistics"][bad_stat]["value"] += 1
        return _Resp(b)
    import requests
    monkeypatch.setattr(requests, "get", get)
    return rc, calls


def _ind_score(d, gid, h, a):
    S = sqlite3.connect(d / "odds" / "scores.db")
    S.executescript("""CREATE TABLE IF NOT EXISTS final_scores (game_id TEXT PRIMARY KEY, provider TEXT, provider_event_id TEXT,
              home_pts INTEGER, away_pts INTEGER, last_update TEXT, fetched_at TEXT);
              CREATE TABLE IF NOT EXISTS score_checks (game_id TEXT PRIMARY KEY, provider TEXT, exact INTEGER, detail TEXT, checked_at TEXT);""")
    S.execute("INSERT INTO final_scores VALUES (?,?,?,?,?,?,?)", (gid, "the_odds_api", "e", h, a, "x", "x")); S.commit()


def test_waits_for_independent_score_and_rejects_points_that_do_not_add_up(tmp_path, monkeypatch):
    _setup(tmp_path)
    rc, _ = _load(tmp_path, monkeypatch)
    rc.main()
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    assert st["accepted"] == [] and "independent" in st["skipped"]["highlightly:0022600000"][0]
    _ind_score(tmp_path, "0022600000", 51, 38)                       # another source says 51: the box sums to 50
    rc, _ = _load(tmp_path, monkeypatch); rc.main()
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    assert st["accepted"] == [] and "add up" in st["skipped"]["highlightly:0022600000"][0]


def test_cycle_verifies_then_accepts_and_never_duplicates(tmp_path, monkeypatch):
    _setup(tmp_path)
    _ind_score(tmp_path, "0022600000", 50, 38)
    rc, calls = _load(tmp_path, monkeypatch)
    rc.main()
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    v = st["providers"]["highlightly"]["validation"]
    assert v["games_compared"] == 10 and v["games_exact"] == 10 and v["status"] == "VERIFIED"
    assert st["accepted"] == ["0022600000"]
    A = sqlite3.connect(tmp_path / "odds" / "alt_results.db")
    box = json.loads(A.execute("SELECT box FROM alt_boxes").fetchone()[0])
    assert box["_source"] == "highlightly" and box["homeTeam"]["score"] == 50
    assert {p["personId"] for p in box["homeTeam"]["players"]} == {1, 2} and box["homeTeam"]["players"][0]["starter"] is None
    n_calls = len(calls)
    rc.main()                                              # second run: nothing pending, nothing re-fetched, no duplicate rows
    assert len(calls) == n_calls and A.execute("SELECT COUNT(*) FROM alt_boxes").fetchone()[0] == 1
    from nba_platform.results.finals import final_boxes, source_text
    fb = final_boxes(str(tmp_path))
    assert fb["0022600000"]["_source"] == "highlightly" and fb["0022600001"]["_source"] == "NBA_OFFICIAL"
    assert "verified" in source_text(fb["0022600000"])


def test_provider_that_disagrees_with_official_settles_nothing(tmp_path, monkeypatch):
    _setup(tmp_path)
    rc, _ = _load(tmp_path, monkeypatch, bad_game=3)        # one point wrong in 1 of 10 verification games -> 90 % < 95 %
    rc.main()
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    assert st["providers"]["highlightly"]["validation"]["status"] == "FAILED" and st["accepted"] == []


def test_identification_and_minutes_guards():
    spec = importlib.util.spec_from_file_location("rc2", os.path.join(ROOT, "scripts", "results_cycle.py"))
    rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
    p = Highlightly.parse(_hl_match(5, 0), _hl_box(0))
    p["players"].append({"ext_id": "9", "name": "Unknown Rookie", "side": "away", "minutes": 4, "pts": 0, "reb": 0, "ast": 0, "fg3m": 0,
                         "fga": 0, "fgm": 0, "fg3a": 0})
    directory = {"james|lebron": ["P1"], "reaves|austin": ["P2"], "curry|stephen": ["P3"], "green|draymond": ["P4"]}
    rows, probs = rc.map_rows(p, {}, directory, {"home": HOME, "away": AWAY})
    assert rows is None and any("unmatched" in x for x in probs)
    rows, _ = rc.map_rows(Highlightly.parse(_hl_match(5, 0), _hl_box(0)), {}, directory, {"home": HOME, "away": AWAY})
    assert rc.minutes_consistent(rows)[0]
    rows[0]["minutes"] = 60                                   # a missing chunk of minutes (e.g. a player absent from the box)
    assert not rc.minutes_consistent(rows)[0]


def test_no_keys_fetch_nothing(tmp_path, monkeypatch):
    os.makedirs(tmp_path / "live"); Store(str(tmp_path / "live" / "prospective.db")).commit()
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path)); monkeypatch.setenv("ODDS_STATE_KEY", "")
    spec = importlib.util.spec_from_file_location("rc3", os.path.join(ROOT, "scripts", "results_cycle.py"))
    rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
    rc.main()
    assert json.load(open(tmp_path / "odds" / "alt_results_status.json"))["state"] == "NO_STATE_KEY"


def test_highlightly_live_shape_boxscores_beside_team():
    doc = _hl_box(0)
    live = [{"team": {k: v for k, v in t["team"].items() if k != "boxScores"}, "boxScores": t["team"]["boxScores"]} for t in doc]
    a, b = Highlightly.parse(_hl_match(5, 0), doc), Highlightly.parse(_hl_match(5, 0), live)
    assert a["players"] == b["players"] and (b["home_pts"], b["away_pts"]) == (50, 38)
    assert all(p["minutes"] == 120 for p in b["players"])



def test_gated_verification_only_when_the_gate_caught_every_wrong_game(tmp_path, monkeypatch):
    _setup(tmp_path, n_verify=21)
    _ind_score(tmp_path, "0022600000", 50, 38)
    rc, _ = _load(tmp_path, monkeypatch, bad_game={3, 7}, bad_stat=1)  # wrong POINTS in 2 of 21: 90 % exact (< 95 %)
    rc.main(); rc.main()                                                  # at most 12 verification games per run
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    v = st["providers"]["highlightly"]["validation"]
    assert v["games_compared"] == 21 and v["games_exact"] == 19 and v["status"] == "VERIFIED" and v["mode"] == "GATED"
    assert v["gate"]["wrong_games_rejected"] == 2 and st["accepted"] == ["0022600000"]


def test_error_the_gate_cannot_see_keeps_the_source_unverified(tmp_path, monkeypatch):
    _setup(tmp_path, n_verify=21)
    _ind_score(tmp_path, "0022600000", 50, 38)
    rc, _ = _load(tmp_path, monkeypatch, bad_game={3, 7}, bad_stat=2)  # wrong REBOUNDS: invisible to the score gate
    rc.main(); rc.main()
    st = json.load(open(tmp_path / "odds" / "alt_results_status.json"))
    v = st["providers"]["highlightly"]["validation"]
    assert v["status"] == "FAILED" and v["gate"]["wrong_games_passed"] == 2 and st["accepted"] == []


def test_name_order_variants_are_matched():
    spec = importlib.util.spec_from_file_location("rc4", os.path.join(ROOT, "scripts", "results_cycle.py"))
    rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
    p = {"players": [{"ext_id": "1", "name": "Yang Hansen", "side": "home", "minutes": 20, "pts": 8, "reb": 5, "ast": 1, "fg3m": 0,
                      "fga": 6, "fgm": 4, "fg3a": 0},
                     {"ext_id": "2", "name": "Yanic Konan Niederhauser", "side": "away", "minutes": 15, "pts": 6, "reb": 4, "ast": 0,
                      "fg3m": 0, "fga": 4, "fgm": 3, "fg3a": 0}]}
    directory = {"yang|hansen": ["P1642905"], "niederhauser|yanickonan": ["P1642949"]}
    rows, probs = rc.map_rows(p, {}, directory, {"home": 1, "away": 2})
    assert probs == [] and [r["player_id"] for r in rows] == ["P1642905", "P1642949"]



def test_subminute_rounding_is_not_an_error_but_never_settles_props():
    spec = importlib.util.spec_from_file_location("rc5", os.path.join(ROOT, "scripts", "results_cycle.py"))
    rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
    z = {k: 0 for k in rc.COMPARE}
    off = [{"player_id": "P1", "played": 1, "minutes": 0.4, **z}]
    alt = [{"player_id": "P1", "played": 0, "minutes": 0, **z}]
    assert rc.compare(off, alt, (1, 1), (1, 1)) == []
    off[0]["reb"] = 1                                          # a real stat the provider lacks is still an error
    assert rc.compare(off, alt, (1, 1), (1, 1))
    p = {"players": [{"ext_id": "1", "name": "LeBron James", "side": "home", "minutes": 0, "dnp": None, **{k: 0 for k in ("pts", "reb", "ast", "fg3m", "fga", "fgm", "fg3a")}}]}
    rows, _ = rc.map_rows(p, {}, {"james|lebron": ["P1"]}, {"home": 1, "away": 2})
    box = rc.to_nba_box("G", {"tip_utc": "t", "home_team_id": 1, "away_team_id": 2}, rows, 0, 0, {}, "highlightly")
    assert box["homeTeam"]["players"][0]["played"] == "?"     # ambiguous: props on him stay pending
