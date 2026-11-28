"""SportsGameOdds alternate results: parsing, identification guards, exact cross-validation gate. SYNTHETIC events only."""
import json
import os
import sqlite3
import subprocess
import sys

from nba_platform.sources import sgo_results as R

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ev(final=True, extra=None):
    res = {"home": {"points": 112}, "away": {"points": 104},
           "A_ONE_1_NBA": {"minutesPlayed": 34.5, "points": 28, "rebounds": 7, "assists": 5, "threePointersMade": 3,
                           "fieldGoalsAttempted": 20, "fieldGoalsMade": 10, "threePointersAttempted": 8},
           "B_TWO_1_NBA": {"minutesPlayed": 0, "points": 0, "rebounds": 0, "assists": 0, "threePointersMade": 0}}
    res.update(extra or {})
    return {"eventID": "SYN1", "status": {"finalized": final, "startsAt": "2026-11-28T00:00:00Z"},
            "teams": {"home": {"teamID": "HOME_NBA", "names": {"long": "Home Team"}}, "away": {"teamID": "AWAY_NBA", "names": {"long": "Away Team"}}},
            "players": {"A_ONE_1_NBA": {"name": "A One", "teamID": "HOME_NBA"}, "B_TWO_1_NBA": {"name": "B Two", "teamID": "AWAY_NBA"},
                        "C_THREE_1_NBA": {"name": "C Three", "teamID": "AWAY_NBA"}},
            "results": {"game": res}}


def test_parse_final_event():
    p = R.parse(_ev())
    assert (p["home_pts"], p["away_pts"]) == (112, 104)
    a = next(x for x in p["players"] if x["sgo_id"] == "A_ONE_1_NBA")
    assert a["side"] == "home" and a["pts"] == 28 and a["fga"] == 20 and a["fg3a"] == 8 and a["minutes"] == 34.5
    assert R.parse(_ev(final=False)) is None


def test_unidentified_player_with_minutes_blocks_the_game():
    p = R.parse(_ev(extra={"C_THREE_1_NBA": {"minutesPlayed": 12, "points": 4, "rebounds": 1, "assists": 0, "threePointersMade": 0}}))
    rows, probs = R.settle_rows(p, {"A_ONE_1_NBA": "P1", "B_TWO_1_NBA": "P2", "C_THREE_1_NBA": None}, {"home": 1, "away": 2})
    assert rows is None and any("unmatched" in x for x in probs)
    rows, probs = R.settle_rows(R.parse(_ev()), {"A_ONE_1_NBA": "P1", "B_TWO_1_NBA": "P2"}, {"home": 1, "away": 2})
    assert probs == [] and {r["player_id"]: r["played"] for r in rows} == {"P1": 1, "P2": 0}


def test_compare_is_exact():
    alt, _ = R.settle_rows(R.parse(_ev()), {"A_ONE_1_NBA": "P1", "B_TWO_1_NBA": "P2"}, {"home": 1, "away": 2})
    off = [{"player_id": "P1", "played": 1, "minutes": 34.4, "pts": 28, "reb": 7, "ast": 5, "fg3m": 3},
           {"player_id": "P2", "played": 0, "minutes": 0, "pts": 0, "reb": 0, "ast": 0, "fg3m": 0}]
    assert R.compare(off, alt, (112, 104), (112, 104)) == []
    off[0]["reb"] = 8
    assert any("reb" in x for x in R.compare(off, alt, (112, 104), (112, 104)))
    assert any("score" in x for x in R.compare(off[:1], alt, (112, 105), (112, 104)))


def test_verification_gate():
    assert R.verification_status({"games_compared": 3, "games_exact": 3}) == "PENDING"
    assert R.verification_status({"games_compared": 10, "games_exact": 10}) == "VERIFIED"
    assert R.verification_status({"games_compared": 12, "games_exact": 11}) == "FAILED"


def test_cycle_without_keys_fetches_nothing(tmp_path):
    env = {**os.environ, "NBA_DATA_DIR": str(tmp_path), "SGO_API_KEY": "", "ODDS_STATE_KEY": ""}
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "alt_results_cycle.py")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.load(open(tmp_path / "odds" / "sgo_results_status.json"))["state"] == "NO_KEY"
    env["SGO_API_KEY"] = "dummy-not-a-real-key"
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "alt_results_cycle.py")], env=env, capture_output=True, text=True, check=True)
    assert json.load(open(tmp_path / "odds" / "sgo_results_status.json"))["state"] == "NO_STATE_KEY"
