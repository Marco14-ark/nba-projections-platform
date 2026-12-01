"""V23 lineups: confirmed vs reported vs projected, late/changed/corrected lineups, identity, retries, starter audit."""
import gzip, importlib.util, json, os
from datetime import datetime, timezone

import pytest

from nba_platform.core.enums import LineupState
from nba_platform.db.store import Store
from nba_platform.injuries.monitor import InjuryMonitor
from nba_platform.lineups.reported import five_from_report, usable
from nba_platform.lineups.resolve import expected_starters, resolve_team
from nba_platform.pipeline.autopilot import Autopilot
from nba_platform.sources.identity import identify
from nba_platform.sources.injury_report import parse_text_lines
from nba_platform.sources.results_providers import Highlightly
from nba_platform.sources.teams import TEAMS
from tests.test_roster_injuries_lineups import POR, REPORT, WAS, _setup_game

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GID, TIP = "0022600500", "2027-01-28T00:00:00+00:00"


@pytest.fixture
def store():
    s = Store()
    for t in TEAMS:
        s.upsert_team(*t)
    _setup_game(s)
    return s


def _dt(s):
    return datetime.fromisoformat(s)


# ------------------------------------------------------------------ confirmed vs projected
def test_projected_starter_is_never_promoted_to_confirmed(store):
    ctx = resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T20:00:00+00:00")
    assert ctx.lineup_state is LineupState.EXPECTED and ctx.confirmed_starters is None
    # an EXPECTED (model) lineup row does not confirm anything
    store.insert_lineup(GID, WAS, "EXPECTED", ["P1", "P2", "P3", "P4", "P5"], "model", "2027-01-27T20:30:00+00:00")
    assert resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T21:00:00+00:00").lineup_state is LineupState.EXPECTED


def test_confirmed_lineup_that_changes_before_tip_uses_the_latest(store):
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P2", "P3", "P4", "P5", "P6"], "nba", "2027-01-27T23:30:00+00:00")
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P1", "P3", "P4", "P5", "P6"], "nba", "2027-01-27T23:50:00+00:00")
    assert resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T23:40:00+00:00").confirmed_starters[0] == "P2"
    assert resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T23:55:00+00:00").confirmed_starters[0] == "P1"


def test_snapshot_before_confirmation_does_not_see_it(store):
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P2", "P3", "P4", "P5", "P6"], "nba", "2027-01-27T23:30:00+00:00")
    ctx = resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T22:00:00+00:00")    # 90-minute snapshot
    assert ctx.lineup_state is LineupState.EXPECTED                                     # no look-ahead


def test_questionable_who_plays_and_player_ruled_out_before_the_game(store):
    InjuryMonitor(store).ingest_official(parse_text_lines(REPORT), datetime(2027, 1, 27, 10, 45, tzinfo=__import__("nba_platform.core.timeutil", fromlist=["ET"]).ET),
                                         observed_at="2027-01-27T15:50:00+00:00")
    ctx = resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T16:00:00+00:00")
    assert "P1" in ctx.out and "P2" in ctx.uncertain                                  # OUT excluded; Q is a scenario
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P2", "P3", "P4", "P5", "P6"], "nba", "2027-01-27T23:35:00+00:00")
    ctx = resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T23:40:00+00:00")
    assert "P2" not in ctx.uncertain                                                   # confirmed starter: he plays
    assert "P1" not in expected_starters(ctx.available(), {"P1": 9.0}, None)          # ruled out never projected to start


def test_lineup_corrected_after_tip_is_ignored(store):
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P2", "P3", "P4", "P5", "P6"], "nba", "2027-01-27T23:30:00+00:00")
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P1", "P3", "P4", "P5", "P6"], "nba", "2027-01-28T00:20:00+00:00")
    ctx = resolve_team(store, GID, WAS, "2027-01-27", "2027-01-27T23:59:00+00:00")     # last pregame moment
    assert ctx.confirmed_starters[0] == "P2"


# ------------------------------------------------------------------ reported (provider) fives
ROSTER = {"alpha|andre": "P1", "beta|kelly": "P2", "gamma|chris": "P3", "wash|will": "P4", "xu|xan": "P5", "yi|yul": "P6", "port|pat": "P10"}
TEAM_OF = {"P1": WAS, "P2": WAS, "P3": WAS, "P4": WAS, "P5": WAS, "P6": WAS, "P10": POR}


def test_reported_five_identity_rules():
    rows = [("Andre Alpha", True, "G"), ("Kelly Beta Jr.", True, "G"), ("Chris Gamma", True, "F"), ("Will Wash", True, "F"),
            ("Xan Xu", True, "C"), ("Yul Yi", False, "C")]
    f = five_from_report(rows, ROSTER, TEAM_OF, WAS, {})
    assert f["complete"] and f["starters"] == ["P1", "P2", "P3", "P4", "P5"]
    wrong_team = rows[:4] + [("Pat Port", True, "C")]                                  # opponent's player: dropped
    f = five_from_report(wrong_team, ROSTER, TEAM_OF, WAS, {})
    assert not f["complete"] and f["n_unidentified"] == 1
    unknown = rows[:4] + [("Nobody Ghost", True, "C")]                                 # unknown identity: never guessed
    assert not five_from_report(unknown, ROSTER, TEAM_OF, WAS, {})["complete"]
    assert identify("Sam Smith", {}, {"smith|sam": ["P201", "P202"]}) is None          # ambiguous directory hit: refused


def test_reported_lineup_published_late_or_from_another_moment_is_not_used():
    e = {"complete": True, "observed_at": "2027-01-27T23:40:00+00:00", "starters": ["P1"]}
    assert usable(e, _dt("2027-01-27T23:45:00+00:00"), TIP)
    assert not usable(e, _dt("2027-01-27T23:30:00+00:00"), TIP)                          # replay before it was seen
    assert not usable({**e, "observed_at": "2027-01-28T00:05:00+00:00"}, _dt("2027-01-28T01:00:00+00:00"), TIP)  # after tip
    assert not usable({**e, "complete": False}, _dt("2027-01-27T23:45:00+00:00"), TIP)


def test_lineup_source_down_or_malformed_yields_nothing():
    assert Highlightly.parse_lineups(None) is None
    assert Highlightly.parse_lineups({"data": []}) is None
    p = Highlightly.parse_lineups({"home": {"team": {"displayName": "Washington Wizards"}, "lineup": [
        {"player": {"name": "Andre Alpha"}, "isStarter": True}, {"player": "Chris Gamma", "isStarter": "yes"}]}, "away": {}})
    assert p["home"][0] == ("Andre Alpha", True, None) and p["home"][1][1] is None     # non-boolean flag is not a starter
    assert p["away"] == []


# ------------------------------------------------------------------ event refresh on lineup news, retries
def test_new_lineup_triggers_event_and_failed_refresh_does_not_consume_it(store, monkeypatch):
    ap = Autopilot(store)
    monkeypatch.setattr(store, "latest_forecast", lambda gid: {"created_at": "2027-01-27T22:00:00+00:00"})
    now = _dt("2027-01-27T23:45:00+00:00")
    assert not ap.lineup_news(GID, now)
    store.insert_lineup(GID, WAS, "CONFIRMED", ["P2", "P3", "P4", "P5", "P6"], "highlightly_reported", "2027-01-27T23:35:00+00:00")
    assert ap.lineup_news(GID, now)
    store.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", (f"{GID}:EVENT:a", f"refresh:{GID}", "2027-01-27T23:40:00+00:00",
                                                          "2027-01-27T23:40:01+00:00", "FAILED", "x"))
    assert ap.lineup_news(GID, now)                                                     # failed attempt: retried
    store.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", (f"{GID}:EVENT:b", f"refresh:{GID}", "2027-01-27T23:42:00+00:00",
                                                          "2027-01-27T23:42:01+00:00", "OK", "EVENT"))
    assert not ap.lineup_news(GID, now)


# ------------------------------------------------------------------ starter audit classification
def _audit_fixture(tmp_path, starters_real, minutes, confirmed_at=None, injury_after=False):
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "s2627").mkdir()
    s = Store(str(D / "live" / "prospective.db"))
    for t in TEAMS:
        s.upsert_team(*t)
    s.upsert_game({"game_id": GID, "season": "2026-27", "game_date_et": "2027-01-27", "tip_utc": TIP,
                   "home_team_id": WAS, "away_team_id": POR, "status": 3, "home_score": 100, "away_score": 90})
    pred = ["P1", "P2", "P3", "P4", "P5"]
    ctx = {"confirmed_starters": {"home": None, "away": None},
           "scenarios": {"home": [{"name": "BASE", "prob": 1.0, "starters": pred}], "away": [{"name": "BASE", "prob": 1.0, "starters": []}]}}
    s.x("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
        "VALUES ('S1', ?, '90M', '2027-01-27T22:30:00+00:00', 'm', 'v', 'h', '{}', 'OK', ?, 1, 10)", (GID, json.dumps(ctx)))
    for p_ in ("P1", "P2", "P3", "P4", "P5", "P6"):
        s.x("INSERT INTO minutes_forecasts (snapshot_id, player_id, team_id, scenario, mean) VALUES ('S1', ?, ?, 'BASE', ?)",
            (p_, WAS, 30.0 if p_ in pred else 14.0))
    if confirmed_at:
        s.insert_lineup(GID, WAS, "CONFIRMED", starters_real, "nba", confirmed_at)
    if injury_after:
        s.x("INSERT INTO injury_status(player_id, team_id, game_id, status, origin, source, observed_at) VALUES ('P5',?,?, 'OUT','OFFICIAL','nba','2027-01-27T23:00:00+00:00')",
            (WAS, GID))
    s.commit()
    pl = lambda pid, st: {"personId": int(pid[1:]), "starter": "1" if st else "0", "name": pid,
                          "statistics": {"minutes": f"PT{int(minutes[pid])}M00.00S", "points": 10, "reboundsTotal": 3, "assists": 2}}
    box = {"gameId": GID, "gameStatus": 3, "homeTeam": {"teamId": WAS, "teamTricode": "WAS", "players": [pl(p, p in starters_real) for p in minutes]},
           "awayTeam": {"teamId": POR, "teamTricode": "POR", "players": []}}
    with gzip.open(D / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write(json.dumps({"gameId": GID, "box": box}) + "\n")
    spec = importlib.util.spec_from_file_location("sa", os.path.join(ROOT, "scripts", "eval", "starters_audit.py"))
    sa = importlib.util.module_from_spec(spec); spec.loader.exec_module(sa)
    return sa, str(D)


def test_audit_projected_starter_who_came_off_the_bench_and_bench_player_with_many_minutes(tmp_path):
    # P5 projected starter came off the bench (6 min); P6 started and played 36 (bench player with many minutes)
    sa, D = _audit_fixture(tmp_path, ["P1", "P2", "P3", "P4", "P6"], {"P1": 34, "P2": 33, "P3": 30, "P4": 29, "P5": 6, "P6": 36})
    rows = [r for r in sa.audit(D) if r["team"] == "WAS"]
    assert rows[0]["correct"] == 4
    e = {x["kind"]: x for x in rows[0]["errors"]}
    assert e["FALSE_STARTER"]["player_id"] == "P5" and e["FALSE_STARTER"]["cause"] == "NO_NEW_INFORMATION"
    assert e["FALSE_STARTER"]["min_error"] == pytest.approx(6 - 30) and e["MISSED_STARTER"]["min_error"] == pytest.approx(36 - 14)
    s = sa.summarize(rows)
    assert s["overall_last_snapshot"]["accuracy"] == 0.8 and s["projected_only"]["team_games"] == 1


def test_audit_starter_with_few_minutes_is_correct_starter_but_minutes_error_is_kept(tmp_path):
    sa, D = _audit_fixture(tmp_path, ["P1", "P2", "P3", "P4", "P5"], {"P1": 34, "P2": 33, "P3": 30, "P4": 29, "P5": 9, "P6": 30})
    rows = [r for r in sa.audit(D) if r["team"] == "WAS"]
    assert rows[0]["correct"] == 5 and rows[0]["errors"] == []                         # starting is not the same as minutes


def test_audit_separates_late_confirmation_and_late_injury_from_model_errors(tmp_path):
    sa, D = _audit_fixture(tmp_path, ["P1", "P2", "P3", "P4", "P6"], {"P1": 34, "P2": 33, "P3": 30, "P4": 29, "P5": 0, "P6": 30},
                           confirmed_at="2027-01-27T23:30:00+00:00")
    e = [x for r in sa.audit(D) for x in r["errors"] if x["kind"] == "FALSE_STARTER"][0]
    assert e["cause"] == "CONFIRMED_AFTER_SNAPSHOT"                                     # published after the 90M snapshot
    sa2, D2 = _audit_fixture(tmp_path / "b", ["P1", "P2", "P3", "P4", "P6"], {"P1": 34, "P2": 33, "P3": 30, "P4": 29, "P5": 0, "P6": 30},
                             injury_after=True)
    e2 = [x for r in sa2.audit(D2) for x in r["errors"] if x["kind"] == "FALSE_STARTER"][0]
    assert e2["cause"] == "INJURY_NEWS_AFTER"


def test_lineup_budget_reserves_pregame_and_caches_match_ids(tmp_path, monkeypatch):
    """V25: verification/post-game work can never consume the quota still needed for today's pregame captures, and a
    match id is looked up once (then one request per capture)."""
    spec = importlib.util.spec_from_file_location("lc", os.path.join(ROOT, "scripts", "lineups_cycle.py"))
    lc = importlib.util.module_from_spec(spec)
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "odds").mkdir()
    s = Store(str(D / "live" / "prospective.db"))
    for t in TEAMS:
        s.upsert_team(*t)
    now = datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc)
    for i in range(8):                                    # 8 games tonight, tip 00:00Z (inside the reserve horizon)
        s.upsert_game({"game_id": f"G{i}", "season": "2026-27", "game_date_et": "2026-12-01", "tip_utc": "2026-12-02T00:00:00+00:00",
                       "home_team_id": TEAMS[2 * i][0], "away_team_id": TEAMS[2 * i + 1][0], "status": 1})
    s.commit()
    calls = {"matches": 0, "lineups": 0}

    class FakeHL:
        def __init__(self, key): self.calls = 0
        def matches(self, d):
            self.calls += 1; calls["matches"] += 1
            return [{"id": f"M{i}", "homeTeam": {"displayName": TEAMS[2 * i][2] + " " + TEAMS[2 * i][3]},
                     "awayTeam": {"displayName": TEAMS[2 * i + 1][2] + " " + TEAMS[2 * i + 1][3]}, "date": "2026-12-02T00:00:00Z"} for i in range(8)], None
        def lineups(self, mid):
            self.calls += 1; calls["lineups"] += 1
            return {"teams": {}, "home": [], "away": []}, None
    monkeypatch.setenv("NBA_DATA_DIR", str(D)); monkeypatch.setenv("HIGHLIGHTLY_API_KEY", "k"); monkeypatch.setenv("ODDS_STATE_KEY", "k")
    monkeypatch.setenv("LINEUPS_NOW", now.isoformat())
    spec.loader.exec_module(lc)
    monkeypatch.setattr(lc, "Highlightly", FakeHL)
    lc.main()
    st = json.load(open(D / "odds" / "lineups_status.json"))
    assert st["pregame_reserve"] >= 8 * lc.PREGAME_PER_GAME
    assert calls["matches"] == 1 and calls["lineups"] == 8          # one list call, one capture per game
    monkeypatch.setenv("LINEUPS_NOW", (now + __import__("datetime").timedelta(minutes=40)).isoformat())
    spec.loader.exec_module(lc); monkeypatch.setattr(lc, "Highlightly", FakeHL)
    lc.main()
    assert calls["matches"] == 1 and calls["lineups"] == 16         # cached ids: no second /matches call


def test_shared_highlightly_budget_priority(tmp_path):
    """V26: pregame lineup captures keep their reserve; results and secondary work only use what is left."""
    import sqlite3
    from nba_platform.sources import hl_budget as HB
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "odds").mkdir()
    s = Store(str(D / "live" / "prospective.db"))
    for t in TEAMS:
        s.upsert_team(*t)
    now = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)
    for i in range(8):
        s.upsert_game({"game_id": f"G{i}", "season": "2026-27", "game_date_et": "2026-12-01", "tip_utc": "2026-12-02T00:00:00+00:00",
                       "home_team_id": TEAMS[2 * i][0], "away_team_id": TEAMS[2 * i + 1][0], "status": 1})
    s.commit()
    L = sqlite3.connect(str(D / "odds" / "lineups.db")); L.execute("CREATE TABLE usage (at TEXT, calls INTEGER)")
    L.execute("CREATE TABLE obs (game_id TEXT, observed_at TEXT, phase TEXT)"); L.execute("INSERT INTO usage VALUES (?,?)", (now.isoformat(), 40)); L.commit()
    A = sqlite3.connect(str(D / "odds" / "alt_results.db")); A.execute("CREATE TABLE alt_usage (provider TEXT, at TEXT, calls INTEGER, credits INTEGER)")
    A.execute("INSERT INTO alt_usage VALUES ('highlightly', ?, 30, 0)", (now.isoformat(),)); A.commit()
    assert HB.pregame_reserve(str(D), now) == 24                      # 8 games x 3 captures
    assert HB.available(str(D), now, "lineups_pregame") == 25         # 100 - 5 - 40 - 30
    assert HB.available(str(D), now, "results") == 1                  # 25 left, 24 reserved for tonight's lineups
