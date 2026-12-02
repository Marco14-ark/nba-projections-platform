"""V38: the stored schedule (cdn.nba.com refuses the runner) is re-verified against independent sources with the same
matching the odds use; only a time two sources agree on is corrected; no NBA id is ever invented."""
from datetime import datetime, timedelta, timezone

from nba_platform.reliability.engine import game_codes
from nba_platform.sources.schedule_verify import apply, verify

NOW = datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc)
iso = lambda h, m=0: (NOW + timedelta(hours=h, minutes=m)).isoformat().replace("+00:00", "Z")
ATL, BOS, DET, MEM, NYK, MIL = 1610612737, 1610612738, 1610612765, 1610612763, 1610612752, 1610612749
STORED = [{"gameId": "0022600327", "t": iso(8), "h": DET, "a": MEM, "st": 1},
          {"gameId": "0022600329", "t": iso(8, 30), "h": BOS, "a": ATL, "st": 1},
          {"gameId": "0022600331", "t": iso(9), "h": MIL, "a": NYK, "st": 1},
          {"gameId": "0022600399", "t": iso(30), "h": ATL, "a": BOS, "st": 1},
          {"gameId": "0022600100", "t": iso(-200), "h": ATL, "a": DET, "st": 3}]


def test_states_and_corrections_only_with_two_agreeing_sources():
    toa = [("Detroit Pistons", "Memphis Grizzlies", iso(8, 10)),          # within tolerance
           ("Boston Celtics", "Atlanta Hawks", iso(9, 30)),               # one hour later ...
           ("Milwaukee Bucks", "New York Knicks", iso(10)),               # single source disagrees
           ("Boston Celtics", "Detroit Pistons", iso(20))]                # NBA teams, no stored game: never invented
    hl = [("Detroit Pistons", "Memphis Grizzlies", iso(8)), ("Boston Celtics", "Atlanta Hawks", iso(9, 30))]   # ... confirmed
    r = verify(STORED, {"the_odds_api_events": {"events": toa}, "highlightly": {"events": hl}}, NOW)
    st = {g: v["state"] for g, v in r["games"].items()}
    assert st == {"0022600327": "VERIFIED", "0022600329": "TIME_CHANGED", "0022600331": "TIME_UNCONFIRMED", "0022600399": "NOT_LISTED"}
    assert "0022600100" not in r["games"]                                  # finished games are not re-checked
    assert r["unscheduled"] == [{"source": "the_odds_api_events", "home": "Boston Celtics", "away": "Detroit Pistons", "commence": iso(20)}]
    new = {g["gameId"]: g for g in apply(STORED, r)}
    assert new["0022600329"]["t"] == iso(9, 30) and new["0022600329"]["t_stored"] == iso(8, 30)
    assert new["0022600331"]["t"] == iso(9)                                # one source alone never moves a tip


def test_no_source_reachable_verifies_nothing():
    r = verify(STORED, {"the_odds_api_events": {"events": [], "error": "NO_KEY"}, "highlightly": {"events": [], "error": "BUDGET"}}, NOW)
    assert set(v["state"] for v in r["games"].values()) == {"NOT_LISTED"} and not r["changes"]


def test_stale_schedule_warning_clears_only_with_a_recent_verification():
    old = "2026-11-28T20:49:13Z"
    fr = {"schedule_captured_at": old}
    assert "A_SCHEDULE_STALE" in game_codes({}, fr, None, True, now=NOW)
    assert "A_SCHEDULE_STALE" not in game_codes({}, {**fr, "schedule_verified_at": NOW.isoformat()}, None, True, now=NOW)
    assert "A_SCHEDULE_STALE" in game_codes({}, {**fr, "schedule_verified_at": "2026-11-29T00:00:00+00:00"}, None, True, now=NOW)
