"""Roster validation from official evidence keyed by personId (synthetic evidence only)."""
from nba_platform.roster.validate import RosterBook, check_game

LAL, HOU, MIA, MIL = 1610612747, 1610612745, 1610612748, 1610612749


def _book():
    b = RosterBook()
    b.add("P1", MIA, "2026-11-20T03:00:00+00:00", "BOX")             # last played for MIA
    b.add("P1", MIL, "2026-11-28T16:51:00+00:00", "ROSTER")          # official roster now lists MIL -> traded
    b.add("P2", LAL, "2026-11-27T03:00:00+00:00", "BOX")
    b.add("P2", LAL, "2026-11-28T16:51:00+00:00", "ROSTER")
    b.add("P3", HOU, "2026-11-27T03:00:00+00:00", "BOX")
    b.add("P3", HOU, "2026-11-28T21:45:00Z", "INJURY")                  # mixed timestamp formats
    return b


def test_movement_detected_by_id_not_name():
    b = _book()
    mv = b.movement("P1")
    assert mv["from_team"] == MIA and mv["to_team"] == MIL and mv["evidence"] == "ROSTER"
    assert b.movement("P2") is None and b.current("P3").source == "INJURY"


def test_forecast_on_wrong_team_is_roster_uncertain():
    b = _book()
    proj = [{"player_id": "P1", "player": "A", "team_id": MIA, "minutes": 30}, {"player_id": "P2", "player": "B", "team_id": LAL, "minutes": 28}]
    r = check_game(b, proj, LAL, MIA)
    assert r["status"] == "ROSTER_UNCERTAIN" and r["conflicts"][0]["official_team"] == MIL and r["conflicts"][0]["in_this_game"] is False


def test_unverified_rotation_player_and_low_minutes_ignored():
    b = _book()
    assert check_game(b, [{"player_id": "PX", "player": "X", "team_id": LAL, "minutes": 20}], LAL, HOU)["unverified"]
    assert check_game(b, [{"player_id": "PX", "player": "X", "team_id": LAL, "minutes": 4}], LAL, HOU)["status"] == "OK"
    assert check_game(b, [{"player_id": "P2", "player": "B", "team_id": LAL, "minutes": 30},
                          {"player_id": "P3", "player": "C", "team_id": HOU, "minutes": 30}], LAL, HOU)["status"] == "OK"
