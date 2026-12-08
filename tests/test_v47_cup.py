"""V47 NBA Cup: identification by phase, regular-season flag, and knockout placeholders filled only on agreement."""
from datetime import datetime, timezone

from nba_platform.sources import cup
from nba_platform.sources.schedule_verify import apply, verify


def test_reference_phases_and_regular_season_flag():
    g = cup.classify("0022600015")                       # East Group C
    assert g["phase"] == "GROUP" and g["group"] == "C" and g["counts_regular_season"] and not g["knockout"]
    q = cup.classify("0022601202")
    assert q["phase"] == "QUARTERFINAL" and q["knockout"] and q["counts_regular_season"]
    s = cup.classify("0022601229")
    assert s["phase"] == "SEMIFINAL" and s["conference"] == "East" and s["counts_regular_season"]
    f = cup.classify("0062600001")
    assert f["phase"] == "FINAL" and f["neutral"] is True and f["counts_regular_season"] is False
    assert cup.classify("0022601216") is None                 # ordinary regular-season game
    assert cup.competition_key("0022601216") == "REGULAR" and cup.competition_key("0022601229") == "NBA_CUP_KNOCKOUT"


def test_schedule_row_fields_win_and_unknown_006_is_final():
    row = {"cl": "Emirates NBA Cup", "csl": "West Semifinal", "cst": "in-season-knockout", "neu": False}
    c = cup.classify("0022609999", row)
    assert c["phase"] == "SEMIFINAL" and c["source"] == "schedule" and c["phase_label"] == "Semifinal · Oeste"
    assert cup.classify("0062700001")["phase"] == "FINAL"     # a later season's Championship by its game type


def _stored():
    return [{"gameId": "0022601229", "t": "2026-12-08T05:00:00Z", "h": 0, "a": 0, "st": 1},          # TBD tip
            {"gameId": "0062600001", "t": "2026-12-12T01:00:00Z", "h": 0, "a": 0, "st": 1},
            {"gameId": "0022601216", "t": "2026-12-11T00:00:00Z", "h": 1610612766, "a": 1610612752, "st": 1}]


def test_placeholder_filled_only_with_two_agreeing_sources():
    now = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
    one = {"a": {"events": [("Atlanta Hawks", "Boston Celtics", "2026-12-09T00:00:00Z")]}}
    assert not verify(_stored(), one, now)["placeholders_filled"]                     # a single source: never
    two = {"a": {"events": [("Atlanta Hawks", "Boston Celtics", "2026-12-09T00:10:00Z")]},
           "b": {"events": [("Atlanta Hawks", "Boston Celtics", "2026-12-09T00:00:00.000Z")]}}
    r = verify(_stored(), two, now)
    f = r["placeholders_filled"]["0022601229"]
    assert (f["h"], f["a"]) == (1610612737, 1610612738) and f["t"] == "2026-12-09T00:00:00Z"
    g = {x["gameId"]: x for x in apply(_stored(), r)}["0022601229"]
    assert g["ht"] == "ATL" and g["at"] == "BOS" and g["teams_from"] == ["a", "b"]
    assert not r["unscheduled"]


def test_disagreeing_sources_or_wrong_time_never_fill():
    now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    dis = {"a": {"events": [("Atlanta Hawks", "San Antonio Spurs", "2026-12-12T01:00:00Z")]},
           "b": {"events": [("Memphis Grizzlies", "Boston Celtics", "2026-12-12T01:00:00Z")]}}
    assert not verify(_stored(), dis, now)["placeholders_filled"]
    late = {"a": {"events": [("Atlanta Hawks", "San Antonio Spurs", "2026-12-12T03:00:00Z")]},
            "b": {"events": [("Atlanta Hawks", "San Antonio Spurs", "2026-12-12T03:00:00Z")]}}
    assert not verify(_stored(), late, now)["placeholders_filled"]                  # 2 h off a set tip
    ok = {"a": {"events": [("Atlanta Hawks", "San Antonio Spurs", "2026-12-12T01:00:00Z")]},
          "b": {"events": [("Atlanta Hawks", "San Antonio Spurs", "2026-12-12T01:05:00Z")]}}
    assert verify(_stored(), ok, now)["placeholders_filled"]["0062600001"]["h"] == 1610612737
