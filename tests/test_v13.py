"""V13: sportsbook integration hardening — odds conversion, push handling, spread/ML/team-total identities,
Monte Carlo coherence and intervals, player/game/market correspondence, duplicates, stale and incoherent
offers, research mode, pre-tip line integrity, rolling free-plan budget, ranking, and licensed-data storage.
All quotes here are SYNTHETIC test values and are never published."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from nba_platform.odds import pricing as P
from nba_platform.odds import rank as R
from nba_platform.odds.budget import can_spend, rolling_allowance
from nba_platform.odds.evaluate import build
from nba_platform.odds.match import match_event, team_index
from nba_platform.odds.providers import FetchResult, SportsGameOdds
from nba_platform.odds.store import OddsStore
from nba_platform.odds.value import dist_probs, evaluate, side_probs
from nba_platform.sources.teams import TEAMS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)
CAP = "2026-12-01T00:20:00+00:00"


def _counts(x):
    x = np.asarray(x, dtype=int)
    lo = int(x.min())
    return lo, np.bincount(x - lo).tolist()


def _q(price, line=20.5, side="over", book="draftkings", pid="P1", market="PTS", kind="PLAYER", cap=CAP, team_side=None):
    return {"provider": "sportsgameodds", "book": book, "provider_event_id": "E", "kind": kind, "market": market,
            "team_side": team_side, "player_key": "K", "player_id": pid if kind == "PLAYER" else None, "player_name": "x",
            "side": side, "line": line, "price": price, "available": True, "game_id": "G1", "match_status": "MATCHED",
            "captured_at": cap}


PTS = np.random.default_rng(5).poisson(22, 10000)
PD = {"P1": {"PTS": _counts(PTS)}}


# ------------------------------------------------------------------ odds conversion
@pytest.mark.parametrize("am,dec", [(-110, 1 + 100 / 110), (100, 2.0), (-100, 2.0), (150, 2.5), (-200, 1.5), (325, 4.25), (-1000, 1.1)])
def test_american_decimal_round_trip(am, dec):
    assert np.isclose(P.american_to_decimal(am), dec)
    back = P.decimal_to_american(dec)
    assert back == am or (abs(am) == 100 and abs(back) == 100)


@pytest.mark.parametrize("bad", [0, 50, -99.9])
def test_invalid_american_odds_rejected(bad):
    with pytest.raises(ValueError):
        P.american_to_decimal(bad)
    with pytest.raises(ValueError):
        P.decimal_to_american(1.0)


def test_fair_odds_with_push_uses_conditional_probability():
    # integer line: win 45%, push 10% -> break-even is P(win | no push) = 0.5 -> +100
    assert abs(P.fair_american_with_push(0.45, 0.10)) == pytest.approx(100)          # even money (+100 == -100)
    assert P.ev_per_unit(0.45, 0.10, 100) == pytest.approx(0.0)


# ------------------------------------------------------------------ over / under / push, integer and half lines
def test_integer_line_has_push_half_line_does_not():
    d_int = dist_probs(*_counts(PTS), 22)
    d_half = dist_probs(*_counts(PTS), 22.5)
    assert d_int["push"] == pytest.approx(np.mean(PTS == 22)) and d_int["push"] > 0
    assert d_half["push"] == 0
    assert d_int["over"] + d_int["under"] + d_int["push"] == pytest.approx(1)
    rows = build([_q(-110, 22), _q(-110, 22, "under")], None, PD, None, {}, NOW, True, set(), False, {})
    over = next(r for r in rows if r["side"] == "over")
    assert over["p_push"] == pytest.approx(np.mean(PTS == 22), abs=1e-4)
    # EV counts the push as a refund: p_win*(dec-1) - p_lose
    pw, pp = np.mean(PTS > 22), np.mean(PTS == 22)
    assert over["ev"] == pytest.approx(pw * (100 / 110) - (1 - pw - pp), abs=1e-3)


# ------------------------------------------------------------------ spreads / moneyline / team totals
def test_spread_positive_and_negative_with_pushes():
    rng = np.random.default_rng(9)
    margin = rng.integers(-20, 25, 20000)
    m = {"MARGIN": _counts(margin)}
    for L in (-7.5, -7, -1, 0, 3, 3.5, 12):
        h = side_probs("SPREAD", "home", L, m)
        a = side_probs("SPREAD", "away", -L, m)
        assert h["win"] == pytest.approx(np.mean(margin + L > 0))
        assert a["win"] == pytest.approx(np.mean(-margin - L > 0))
        assert h["push"] == pytest.approx(np.mean(margin + L == 0)) == a["push"]
        assert h["win"] + a["win"] + h["push"] == pytest.approx(1)


def test_spread_pair_must_be_mirror_lines_of_same_book():
    rng = np.random.default_rng(2)
    gd = {"MARGIN": _counts(rng.integers(-20, 25, 10000))}
    ok = build([_q(-110, -3.5, "home", kind="GAME", market="SPREAD"), _q(-110, 3.5, "away", kind="GAME", market="SPREAD")],
               gd, {}, None, {}, NOW, True, set(), False, {})
    assert all(r["no_vig"] is not None for r in ok)
    bad = build([_q(-110, -3.5, "home", kind="GAME", market="SPREAD"), _q(-110, 4.5, "away", kind="GAME", market="SPREAD")],
                gd, {}, None, {}, NOW, True, set(), False, {})
    assert all("ONE_SIDED_PRICE" in r["blockers"] and r["no_vig"] is None for r in bad)


def test_moneyline_sides_sum_to_one_and_ties_split():
    margin = np.array([5] * 40 + [0] * 20 + [-3] * 40)
    m = {"MARGIN": _counts(margin)}
    h, a = side_probs("ML", "home", None, m)["win"], side_probs("ML", "away", None, m)["win"]
    assert h == pytest.approx(0.5) and a == pytest.approx(0.5) and h + a == pytest.approx(1)


def test_team_total_rows_use_own_team_distribution():
    rng = np.random.default_rng(4)
    h, a = rng.integers(95, 130, 8000), rng.integers(90, 125, 8000)
    gd = {"HOME_PTS": _counts(h), "AWAY_PTS": _counts(a), "TOTAL": _counts(h + a), "MARGIN": _counts(h - a)}
    qs = [_q(-110, 112.5, s, kind="GAME", market="TEAM_TOTAL", team_side="home") for s in ("over", "under")] + \
         [_q(-110, 105.5, s, kind="GAME", market="TEAM_TOTAL", team_side="away") for s in ("over", "under")]
    rows = build(qs, gd, {}, None, {}, NOW, True, set(), False, {})
    got = {(r["team_side"], r["side"]): r["p_model"] for r in rows}
    assert got[("home", "over")] == pytest.approx(np.mean(h > 112.5), abs=1e-4)
    assert got[("away", "under")] == pytest.approx(np.mean(a < 105.5), abs=1e-4)


# ------------------------------------------------------------------ Monte Carlo coherence + interval
def test_model_probability_is_the_simulated_frequency_and_interval_covers_it():
    rows = build([_q(-110), _q(-110, side="under")], None, PD, None, {}, NOW, True, set(), False, {})
    o = next(r for r in rows if r["side"] == "over")
    u = next(r for r in rows if r["side"] == "under")
    assert o["p_model"] == pytest.approx(np.mean(PTS > 20.5), abs=1e-4)
    assert o["p_model"] + u["p_model"] == pytest.approx(1, abs=1e-4)
    assert o["p_ci_low"] < o["p_model"] < o["p_ci_high"]
    lo, hi = P.wilson_interval(o["p_model"], 10000)
    assert o["p_ci_low"] <= lo and o["p_ci_high"] >= hi          # widened by calibration uncertainty


def test_projection_mean_differs_from_probability_of_beating_line():
    skew = np.concatenate([np.zeros(6000, int), np.full(4000, 50)])       # mean 20, but P(>19.5) = 0.4
    rows = build([_q(-110, 19.5), _q(-110, 19.5, "under")], None, {"P1": {"PTS": _counts(skew)}}, None, {}, NOW, True, set(), False, {})
    assert next(r for r in rows if r["side"] == "over")["p_model"] == pytest.approx(0.4)


# ------------------------------------------------------------------ correspondence player / team / game / market
def test_prop_for_player_outside_this_game_is_rejected():
    rows = build([_q(-110, pid="OTHER"), _q(-110, side="under", pid="OTHER")], None, PD, None, {}, NOW, True, set(), False, {},
                 game_players={"P1"})
    assert all(r["blockers"] == ["PLAYER_NOT_IN_GAME"] and r["decision"] == "NO_BET" for r in rows)


def test_event_with_swapped_home_away_is_not_matched():
    idx = team_index([{"team_id": t[0], "tricode": t[1], "city": t[2], "name": t[3]} for t in TEAMS])
    lal = next(t for t in TEAMS if t[1] == "LAL")
    hou = next(t for t in TEAMS if t[1] == "HOU")
    games = [{"game_id": "G1", "home_team_id": hou[0], "away_team_id": lal[0], "tip_utc": "2026-12-01T01:00:00+00:00"}]
    assert match_event("Houston Rockets", "Los Angeles Lakers", "2026-12-01T01:00:00Z", games, idx) == ("G1", "MATCHED")
    assert match_event("Los Angeles Lakers", "Houston Rockets", "2026-12-01T01:00:00Z", games, idx)[0] is None
    assert match_event("Houston Rockets", "Los Angeles Lakers", "2026-12-03T01:00:00Z", games, idx)[0] is None


def test_sgo_markets_map_to_canonical_codes():
    ev = {"eventID": "E", "teams": {"home": {"names": {"long": "Houston Rockets"}}, "away": {"names": {"long": "Los Angeles Lakers"}}},
          "status": {"startsAt": "2026-12-01T01:00:00Z"}, "players": {"LUKA_DONCIC_1_NBA": {"name": "Luka Doncic"}},
          "odds": {f"{st}-LUKA_DONCIC_1_NBA-game-ou-{sd}": {"statID": st, "statEntityID": "LUKA_DONCIC_1_NBA", "periodID": "game",
                                                            "betTypeID": "ou", "sideID": sd,
                                                            "byBookmaker": {"fanduel": {"odds": "-110", "overUnder": "9.5"}}}
                   for st in ("fieldGoalsAttempted", "threePointersAttempted", "points+rebounds") for sd in ("over", "under")}}
    got = {(q.market, q.side) for q in SportsGameOdds.parse_event(ev)}
    assert got == {(m, s) for m in ("FGA", "3PA", "PR") for s in ("over", "under")}


# ------------------------------------------------------------------ duplicates, stale and inconsistent offers
def test_duplicate_quotes_keep_latest_capture_only():
    old = _q(-150, cap="2026-12-01T00:00:00+00:00")
    new = _q(-110, cap="2026-12-01T00:25:00+00:00")
    rows = build([new, old, _q(-110, side="under")], None, PD, None, {}, NOW, True, set(), False, {})
    overs = [r for r in rows if r["side"] == "over"]
    assert len(overs) == 1 and overs[0]["price"] == -110


def test_stale_odds_blocked():
    rows = build([_q(-110, cap="2026-11-30T21:00:00+00:00"), _q(-110, side="under", cap="2026-11-30T21:00:00+00:00")],
                 None, PD, None, {"PTS": {"status": "VALIDATED"}}, NOW, True, set(), False, {})
    assert all("STALE_ODDS" in r["blockers"] for r in rows)


def test_incoherent_offer_is_not_devigged():
    rows = build([_q(150), _q(150, side="under")], None, PD, None, {}, NOW, True, set(), False, {})   # implied sum 0.8 < 1
    assert all("INCONSISTENT_OFFER" in r["blockers"] and r["no_vig"] is None for r in rows)


def test_books_are_never_mixed():
    rows = build([_q(-110, book="draftkings"), _q(-110, side="under", book="fanduel")], None, PD, None, {}, NOW, True, set(), False, {})
    assert all("ONE_SIDED_PRICE" in r["blockers"] and r["no_vig"] is None for r in rows)
    assert {(r["book"], r["side"]) for r in rows} == {("draftkings", "over"), ("fanduel", "under")}


# ------------------------------------------------------------------ research mode / decisions
def test_research_flag_only_when_market_validation_is_the_sole_blocker():
    e = evaluate(0.62, 0, 10000, -110, -110, 0.01, ["NOT_VALIDATED_VS_MARKET"], 10)
    assert e["decision"] == "NO_BET" and e["research"] is True
    e = evaluate(0.62, 0, 10000, -110, -110, 0.01, ["NOT_VALIDATED_VS_MARKET"], 500)
    assert e["research"] is False and "STALE_ODDS" in e["blockers"]
    e = evaluate(0.50, 0, 10000, -110, -110, 0.01, ["NOT_VALIDATED_VS_MARKET"], 10)
    assert e["research"] is False and "NO_CONSERVATIVE_EDGE" in e["blockers"]


def test_rank_orders_value_then_research_then_no_bet_and_discounts_quality():
    base = {"kind": "PLAYER", "odds_age_min": 5, "uncertainty": 0.01, "blockers": []}
    v = R.annotate({**base, "decision": "VALUE", "ev_conservative": 0.02}, forecast_age_min=30, minutes={"mean": 34, "p10": 30, "p90": 38}, p_dnp=0.01)
    r1 = R.annotate({**base, "decision": "NO_BET", "research": True, "ev_conservative": 0.08, "blockers": ["NOT_VALIDATED_VS_MARKET"]},
                    forecast_age_min=30, minutes={"mean": 34, "p10": 30, "p90": 38}, p_dnp=0.01)
    r2 = R.annotate({**base, "decision": "NO_BET", "research": True, "ev_conservative": 0.08, "blockers": ["NOT_VALIDATED_VS_MARKET"]},
                    forecast_age_min=30, minutes={"mean": 14, "p10": 2, "p90": 26}, p_dnp=0.2, own_status="QUESTIONABLE")
    nb = R.annotate({**base, "decision": "NO_BET", "ev_conservative": -0.03}, forecast_age_min=30)
    assert [x["status"] for x in sorted([nb, r2, v, r1], key=R.sort_key)] == ["VALUE", "RESEARCH", "RESEARCH", "NO_BET"]
    assert r1["score"] > r2["score"] and r1["confidence"] == "ALTA" and r2["confidence"] == "BAJA"
    assert nb["score"] == -0.03


# ------------------------------------------------------------------ pre-tip integrity
def test_quotes_at_or_after_tip_never_used_pregame():
    st = OddsStore()
    ev = [{"provider_event_id": "E", "game_id": "G1", "match_status": "MATCHED"}]
    st.record(FetchResult("sportsgameodds", "x", "2026-12-01T00:40:00+00:00", 200, True), [_q(-110)], ev)
    st.record(FetchResult("sportsgameodds", "x", "2026-12-01T01:00:00+00:00", 200, True), [_q(+300)], ev)   # at tip
    pre = st.current(game_id="G1", before="2026-12-01T01:00:00+00:00")
    assert [q["price"] for q in pre] == [-110]
    lf = st.last_ok_fetch_before("sportsgameodds", "2026-12-01T01:00:00+00:00", "E")
    assert lf["requested_at"] == "2026-12-01T00:40:00+00:00"


# ------------------------------------------------------------------ free plan: rolling 30-day budget
def test_rolling_budget_spreads_quota_over_window():
    b = rolling_allowance(2500, used_window=0, used_today=0, window_days=30)
    assert b["daily_share"] == pytest.approx(2250 / 30) and can_spend(b, 15)
    assert not can_spend(rolling_allowance(2500, used_window=2240, used_today=0, window_days=30), 15)
    assert not can_spend(rolling_allowance(2500, used_window=100, used_today=74, window_days=30), 15)
    assert SportsGameOdds.window_days == 30 and SportsGameOdds.monthly_limit == 2500


# ------------------------------------------------------------------ licensed data never stored in clear
def _odds_db(path, rows=True):
    st = OddsStore(str(path))
    if rows:
        st.record(FetchResult("sportsgameodds", "x", CAP, 200, True), [_q(-110)], [{"provider_event_id": "E", "game_id": "G1", "match_status": "MATCHED"}],
                  synthetic=True)
    st.c.close()


def _tool(*a, key=None):
    env = {**os.environ}
    env.pop("ODDS_STATE_KEY", None)
    if key:
        env["ODDS_STATE_KEY"] = key
    return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "state_tool.py"), *a], env=env, capture_output=True, text=True)


def test_state_pack_drops_licensed_odds_without_key(tmp_path):
    (tmp_path / "odds").mkdir()
    _odds_db(tmp_path / "odds" / "odds.db")
    out = _tool("pack", str(tmp_path))
    assert out.returncode == 0, out.stderr
    assert not list((tmp_path / "odds").glob("odds.db*"))


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not available")
def test_state_pack_encrypts_licensed_odds_and_restores(tmp_path):
    (tmp_path / "odds").mkdir()
    (tmp_path / "live").mkdir()
    _odds_db(tmp_path / "odds" / "odds.db")
    sqlite3.connect(tmp_path / "live" / "x.db").execute("CREATE TABLE t(a)").connection.commit()
    assert _tool("pack", str(tmp_path), key="k-test").returncode == 0
    parts = list((tmp_path / "odds").glob("odds.db.gz.enc.part*"))
    assert parts and not list((tmp_path / "odds").glob("odds.db.gz.part*"))
    assert b"SQLite format" not in parts[0].read_bytes() and b"draftkings" not in parts[0].read_bytes()
    assert list((tmp_path / "live").glob("x.db.gz.part*"))                 # model DBs unchanged: plain gzip
    assert _tool("restore", str(tmp_path)).returncode == 0                  # no key: left encrypted
    assert not (tmp_path / "odds" / "odds.db").exists()
    assert _tool("restore", str(tmp_path), key="k-test").returncode == 0
    c = sqlite3.connect(tmp_path / "odds" / "odds.db")
    assert c.execute("SELECT book, price FROM odds_quotes").fetchall() == [("draftkings", -110)]


def test_odds_cycle_with_provider_key_but_no_state_key_fetches_nothing(tmp_path):
    from nba_platform.db.store import Store
    (tmp_path / "live").mkdir()
    Store(str(tmp_path / "live" / "prospective.db")).commit()
    env = {**os.environ, "NBA_DATA_DIR": str(tmp_path), "SGO_API_KEY": "dummy-not-a-real-key", "ODDS_API_KEY": "", "ODDS_STATE_KEY": ""}
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "odds_cycle.py")], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    st = json.load(open(tmp_path / "odds" / "odds_status.json"))
    assert st["providers"]["sportsgameodds"]["state"] == "NO_STATE_KEY"
    c = sqlite3.connect(tmp_path / "odds" / "odds.db")
    assert c.execute("SELECT COUNT(*) FROM odds_fetches").fetchone()[0] == 0
