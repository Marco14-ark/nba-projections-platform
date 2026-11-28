"""Bovada (public feed) + The Odds API props budget + scoped withdrawals. SYNTHETIC payloads only."""
import json
from datetime import datetime, timedelta, timezone

from nba_platform.odds.providers import Bovada, FetchResult, TheOddsAPI
from nba_platform.odds.store import OddsStore


def _oc(t, price, hc=None, comp=None):
    p = {"american": price}
    if hc is not None:
        p["handicap"] = hc
    return {"description": t, "type": t[0].upper() if t in ("Over", "Under") else t, "status": "O", "competitorId": comp, "price": p}


def _ev():
    g = {"period": {"description": "Game"}, "status": "O"}
    return {"id": 1, "startTime": 1795903200000, "competitors": [{"id": "h", "name": "Home Team", "home": True}, {"id": "a", "name": "Away Team", "home": False}],
            "displayGroups": [
                {"description": "Game Lines", "markets": [
                    {**g, "description": "Moneyline", "key": "2W-12", "outcomes": [{**_oc("H", "-150"), "type": "H"}, {**_oc("A", "+130"), "type": "A"}]},
                    {**g, "description": "Point Spread", "key": "2W-HCAP", "outcomes": [{**_oc("H", "-110", "-3.5"), "type": "H"}, {**_oc("A", "-110", "3.5"), "type": "A"}]},
                    {**g, "description": "Total", "key": "2W-OU", "outcomes": [_oc("Over", "-110", "221.5"), _oc("Under", "-110", "221.5")]}]},
                {"description": "Alternate Lines", "markets": [
                    {**g, "description": "Total Points - Home Team", "key": "2W-OU", "outcomes": [_oc("Over", "-115", "112.5"), _oc("Under", "-105", "112.5")]}]},
                {"description": "Player Points", "markets": [
                    {**g, "description": "Total Points - Synth Player (HOM)", "key": "2W-OU", "outcomes": [_oc("Over", "-260", "14.5"), _oc("Under", "+190", "14.5")]},
                    {**g, "description": "Total Points - Synth Player (HOM)", "key": "2W-OU", "outcomes": [_oc("Over", "-115", "17.5"), _oc("Under", "-105", "17.5")]},
                    {**g, "description": "Total Points - Synth Player (HOM)", "key": "2W-OU", "outcomes": [_oc("Over", "EVEN", "16.5")]},
                    {"period": {"description": "1st Quarter"}, "status": "O", "description": "Total Points - Synth Player (HOM)", "key": "2W-OU",
                     "outcomes": [_oc("Over", "-110", "4.5"), _oc("Under", "-110", "4.5")]}]}]}


def test_bovada_parse_game_lines_team_totals_and_main_player_line():
    qs = Bovada.parse_event(_ev())
    got = {(q.market, q.team_side, q.side, q.line, q.price) for q in qs}
    assert ("ML", None, "home", None, -150) in got and ("SPREAD", None, "away", 3.5, -110) in got
    assert ("TOTAL", None, "over", 221.5, -110) in got and ("TEAM_TOTAL", "home", "under", 112.5, -105) in got
    pl = [(q.player_name, q.market, q.side, q.line, q.price) for q in qs if q.kind == "PLAYER"]
    assert sorted(pl) == [("Synth Player", "PTS", "over", 17.5, -115), ("Synth Player", "PTS", "under", 17.5, -105)]   # balanced main line, game period only


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._b, self.content, self.headers = code, body, json.dumps(body).encode(), {"x-requests-last": "1"}

    def json(self):
        return self._b


class _Sess:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, headers=None, timeout=0):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        for k, v in self.routes.items():
            if k in url:
                return v
        return _Resp(404, {})


def test_bovada_disabled_by_default():
    assert Bovada().configured is False


def test_bovada_fetch_honest_user_agent_and_refusal(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    ev = _ev()
    ev["link"] = "/basketball/nba/x"
    sess = _Sess({"/coupon/": _Resp(200, [{"events": [ev]}]), "/v2/events/": _Resp(200, [{"events": [ev]}])})
    t0 = datetime.fromtimestamp(ev["startTime"] / 1000, tz=timezone.utc)
    r = Bovada(session=sess).fetch((t0 - timedelta(hours=1)).isoformat(), (t0 + timedelta(hours=1)).isoformat())
    assert r.ok and r.n_events == 1 and r.quotes and r.cost_units == 2
    assert all("nba-projections-platform" in h["User-Agent"] for _, _, h in sess.calls)
    sess = _Sess({"/coupon/": _Resp(403, {})})
    r = Bovada(session=sess).fetch(t0.isoformat(), t0.isoformat())
    assert not r.ok and r.error == "HTTP_403" and len(sess.calls) == 1


def test_toa_props_only_fetch_uses_event_endpoint():
    sess = _Sess({"/events/E1/odds": _Resp(200, {"id": "E1", "home_team": "Home Team", "away_team": "Away Team", "commence_time": "2026-12-01T00:00:00Z",
                                                "bookmakers": [{"key": "draftkings", "markets": [{"key": "player_points", "outcomes": [
                                                    {"name": "Over", "description": "Synth Player", "price": -110, "point": 20.5},
                                                    {"name": "Under", "description": "Synth Player", "price": -110, "point": 20.5}]}]}]})})
    r = TheOddsAPI(key="k", session=sess).fetch("2026-12-01T00:00:00", "2026-12-01T01:00:00", ["E1"], ["player_points"], game_lines=False)
    assert r.ok and len(sess.calls) == 1 and "/events/E1/odds" in sess.calls[0][0] and r.cost_units == 1
    assert {(q.market, q.side) for q in r.quotes} == {("PTS", "over"), ("PTS", "under")} and ("E1", "PTS") in r.markets_checked


def test_game_lines_fetch_does_not_withdraw_props():
    st = OddsStore()
    base = {"provider": "the_odds_api", "book": "dk", "provider_event_id": "E1", "game_id": "G1", "match_status": "MATCHED", "available": True}
    ev = [{"provider_event_id": "E1", "game_id": "G1", "match_status": "MATCHED"}]
    prop = {**base, "kind": "PLAYER", "market": "PTS", "side": "over", "line": 20.5, "price": -110, "player_key": "K"}
    st.record(FetchResult("the_odds_api", "x", "2026-12-01T00:00:00+00:00", 200, True, markets_checked=[("E1", "PTS")]), [prop], ev)
    ml = {**base, "kind": "GAME", "market": "ML", "side": "home", "line": None, "price": -150}
    st.record(FetchResult("the_odds_api", "x", "2026-12-01T00:30:00+00:00", 200, True, markets_checked=[("E1", "ML")]), [ml], ev)
    assert {q["market"] for q in st.current(game_id="G1")} == {"PTS", "ML"}
    st.record(FetchResult("the_odds_api", "x", "2026-12-01T00:45:00+00:00", 200, True, markets_checked=[("E1", "PTS"), ("E1", "ML")]), [ml], ev)
    assert {q["market"] for q in st.current(game_id="G1")} == {"ML"}          # props really pulled -> withdrawn


def test_every_team_matches_uniquely_including_suffix_collisions():
    from nba_platform.odds.match import _team_of, team_index
    from nba_platform.sources.teams import TEAMS
    idx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    for tid, tri, city, nick in TEAMS:
        assert _team_of(f"{city} {nick}", idx) == tid, (city, nick)        # e.g. Charlotte Hornets vs Brooklyn Nets
        assert _team_of(nick, idx) == tid and _team_of(tri, idx) == tid
        assert _team_of(f"{city} {nick}".upper().replace(" ", "_") + "_NBA", idx) == tid


def test_stale_forecast_never_an_opportunity():
    from nba_platform.odds import rank as R
    row = {"kind": "PLAYER", "decision": "NO_BET", "research": True, "ev_conservative": 0.3, "odds_age_min": 5, "uncertainty": 0.01,
           "blockers": ["NOT_VALIDATED_VS_MARKET"]}
    R.block_stale(row, forecast_age_min=3 * 1440)
    assert row["research"] is False and "STALE_FORECAST" in row["blockers"]
    assert R.annotate(row, forecast_age_min=3 * 1440)["status"] == "NO_BET"
