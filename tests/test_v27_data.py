"""V27: verified recent games into the model logs (observed facts only), provenance, official replacement, no zeros."""
import json, os, sqlite3

from nba_platform.db.store import Store
from nba_platform.results import alt_logs as AL
from nba_platform.sources.teams import TEAMS

H, A = TEAMS[0][0], TEAMS[1][0]
G = {"game_id": "G1", "season": "2026-27", "game_date_et": "2026-11-29", "tip_utc": "2026-11-29T23:00:00+00:00",
     "home_team_id": H, "away_team_id": A, "status": 1}


def _pl(pid, mins, played="1", stats=True):
    st = {"minutes": f"PT{mins:02d}M00.00S", "points": 10, "reboundsTotal": 4, "assists": 2, "threePointersMade": 1,
          "threePointersAttempted": 3, "fieldGoalsAttempted": 8, "fieldGoalsMade": 4} if stats else {"minutes": "PT00M00.00S"}
    return {"personId": pid, "played": played, "statistics": st}


def _box(home_minutes=(36, 34, 33, 32, 30, 25, 20, 18, 12), source="highlightly"):
    hp = [_pl(100 + i, m) for i, m in enumerate(home_minutes)] + [_pl(199, 0, "0", stats=False)]
    ap = [_pl(200 + i, m) for i, m in enumerate((36, 34, 33, 32, 30, 25, 20, 18, 12))]
    return {"gameId": "G1", "gameStatus": 3, "_source": source, "homeTeam": {"teamId": H, "score": 110, "players": hp},
            "awayTeam": {"teamId": A, "score": 101, "players": ap}}


FIVES = {"home": {"P100", "P101", "P102", "P103", "P104"}, "away": {"P200", "P201", "P202", "P203", "P204"}}


def test_rows_are_observed_facts_only():
    rows, why = AL.build_rows(dict(G), _box(), FIVES, {"P199"})
    assert why == "ok"
    by = {r["player_id"]: r for r in rows}
    assert by["P100"]["started"] == 1 and by["P105"]["started"] == 0 and by["P100"]["minutes"] == 36
    assert by["P199"]["played"] == 0 and by["P199"]["not_playing_reason"].startswith("INACTIVE")    # official OUT
    assert by["P100"]["fta"] is None and by["P100"]["tov"] is None          # absent stat stays NULL, never 0
    assert "team_poss_on" not in by["P100"] and "rim_fga" not in by["P100"]  # no play-by-play fields invented


def test_games_that_cannot_be_trusted_are_skipped():
    assert AL.build_rows(dict(G), _box(), {"home": FIVES["home"]}, set())[0] is None                       # a five missing
    assert AL.build_rows(dict(G), _box(home_minutes=(36, 34, 33, 32, 30, 25, 20, 18)), FIVES, set())[0] is None  # 228 min
    bad = _box(); bad["homeTeam"]["players"][0]["played"] = "0"
    assert AL.build_rows(dict(G), bad, FIVES, set())[1].startswith("home: a reported starter")
    assert AL.build_rows(dict(G), _box(source="NBA_OFFICIAL"), FIVES, set())[0] is None                   # official path
    amb = _box(); amb["homeTeam"]["players"].append(_pl(198, 0, "?", stats=False))
    rows, _ = AL.build_rows(dict(G), amb, FIVES, set())
    assert rows and "P198" not in {r["player_id"] for r in rows}                                         # ambiguous: not written
    ot = _box(home_minutes=(40, 39, 38, 37, 35, 28, 24, 15, 9))                                          # 265 = one overtime
    assert AL.build_rows(dict(G), ot, FIVES, set())[1] == "ok"


def test_ingest_provenance_dedup_and_official_replacement(tmp_path, monkeypatch):
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "odds").mkdir(); (D / "s2627").mkdir()
    s = Store(str(D / "live" / "prospective.db"))
    for t in TEAMS:
        s.upsert_team(*t)
    s.upsert_game(G); s.commit()
    monkeypatch.setattr("nba_platform.results.finals.final_boxes", lambda D_: {"G1": _box()})
    L = sqlite3.connect(str(D / "odds" / "lineups.db"))
    L.execute("CREATE TABLE obs (game_id TEXT, team_id INTEGER, side TEXT, observed_at TEXT, phase TEXT, minutes_to_tip REAL, n_listed INTEGER, "
              "n_starters INTEGER, starters TEXT, n_unidentified INTEGER, provider_match_id TEXT)")
    for side in ("home", "away"):
        L.execute("INSERT INTO obs VALUES ('G1', 0, ?, '2026-11-30T05:00:00', 'POSTGAME', -300, 13, 5, ?, 0, 'm')", (side, json.dumps(sorted(FIVES[side]))))
    L.commit()
    r1 = AL.ingest(s, str(D), "2026-12-01T00:00:00+00:00")
    assert r1["ingested"] == ["G1"]
    assert s.q("SELECT status, home_score FROM games WHERE game_id='G1'")[0][0] == 3
    assert {x[0] for x in s.q("SELECT DISTINCT source FROM player_game_logs")} == {"verified:highlightly"}
    n = s.q("SELECT COUNT(*) FROM player_game_logs")[0][0]
    assert AL.ingest(s, str(D), "2026-12-01T00:00:00+00:00")["ingested"] == [] and s.q("SELECT COUNT(*) FROM player_game_logs")[0][0] == n
    # an official box for the same game later: live_forecast deletes the verified rows and writes the official ones
    s.x("DELETE FROM player_game_logs WHERE game_id='G1' AND source IS NOT NULL"); s.commit()
    s.upsert_log({"game_id": "G1", "player_id": "P100", "team_id": H, "game_date_et": "2026-11-29", "started": 1, "played": 1, "minutes": 36.0})
    s.commit()
    assert AL.ingest(s, str(D), "2026-12-01T00:00:00+00:00")["ingested"] == []                         # official present: untouched


def test_rates_ignore_rows_without_play_by_play_fields():
    import pandas as pd
    from tests.synthetic import make_league
    from tests.test_sim import add_box_stats
    from nba_platform.sim.rates import OpportunityRates
    logs, games, *_ = make_league()
    L_, G_ = add_box_stats(logs, games)
    d = "2026-12-01"
    base = OpportunityRates(L_[L_.game_date_et < d], G_, d)
    extra = L_[L_.game_date_et < d].tail(20).copy()
    extra["game_id"] = "ALT"; extra["team_poss_on"] = float("nan"); extra["rim_fga"] = float("nan"); extra["ft_trips"] = float("nan")
    r = OpportunityRates(pd.concat([L_[L_.game_date_et < d], extra]), G_, d)
    pd.testing.assert_frame_equal(r.P, base.P, check_dtype=False)  # verified box rows do not change opportunity rates


def test_shadow_without_the_game_gets_it_from_the_champion(tmp_path, monkeypatch):
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "odds").mkdir()
    champ = Store(str(D / "live" / "prospective.db"))
    for t in TEAMS:
        champ.upsert_team(*t)
    champ.upsert_game(G); champ.commit()
    shadow = Store(str(D / "live" / "shadow_X.db"))
    for t in TEAMS:
        shadow.upsert_team(*t)
    monkeypatch.setattr("nba_platform.results.finals.final_boxes", lambda D_: {"G1": _box()})
    L = sqlite3.connect(str(D / "odds" / "lineups.db"))
    L.execute("CREATE TABLE obs (game_id TEXT, team_id INTEGER, side TEXT, observed_at TEXT, phase TEXT, minutes_to_tip REAL, n_listed INTEGER, "
              "n_starters INTEGER, starters TEXT, n_unidentified INTEGER, provider_match_id TEXT)")
    for side in ("home", "away"):
        L.execute("INSERT INTO obs VALUES ('G1', 0, ?, 'x', 'POSTGAME', -300, 13, 5, ?, 0, 'm')", (side, json.dumps(sorted(FIVES[side]))))
    L.commit()
    assert AL.ingest(champ, str(D), "2026-12-01T00:00:00+00:00")["ingested"] == ["G1"]
    assert AL.ingest(shadow, str(D), "2026-12-01T00:00:00+00:00")["ingested"] == ["G1"]          # same data in every stack
