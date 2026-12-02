"""V30: Champion vs V14 vs V15 on the same prospective observations, scored on real lines through the page's chain."""
import gzip
import json
import sqlite3

import numpy as np
import pytest

from nba_platform.db.store import Store
from nba_platform.odds.evaluate import build
from nba_platform.results import three_way as TW
from nba_platform.sources.teams import TEAMS
from nba_platform.sim.rates import RatesConfig

H, A = TEAMS[0][0], TEAMS[1][0]
CAL = {"eps": 1e-4, "markets": {"PTS": {"a": 1.0, "b": 1.0, "c": -0.04}}}
PROJ = {"CHAMPION": 18.0, "V14": 21.0, "V15": 20.0}            # real points always 22


def _counts(mean):
    x = np.random.default_rng(int(mean * 10)).poisson(mean, 4000)
    return int(x.min()), np.bincount(x - x.min()).tolist()


def _model(path, gid, tip, created, pts, logs=False):
    s = Store(path)
    for t in TEAMS:
        s.upsert_team(*t)
    s.upsert_game({"game_id": gid, "season": "2026-27", "game_date_et": tip[:10], "tip_utc": tip, "home_team_id": H, "away_team_id": A, "status": 3})
    s.x("INSERT OR IGNORE INTO players (player_id, full_name, name_key, created_at) VALUES ('P1','Jugador Uno','uno|jugador','t')")
    if logs:
        for i in range(6):
            s.x("INSERT OR IGNORE INTO player_game_logs (game_id, player_id, team_id, game_date_et, started, played, minutes, fga, fta) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (f"OLD{i}", "P1", H, f"2026-11-{10 + i}", 1, 1, 36.0, 25, 10))
    sid = f"{gid}:{created}"
    s.x("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (sid, gid, "30M", created, "m", "v", "h", "{}", "OK", "{}", 1, 4000))
    for mk, mean in (("PTS", pts), ("FGA", pts * 0.8)):
        s.x("INSERT INTO prop_forecasts (snapshot_id, player_id, team_id, market, scenario, mean, p10, p90, minutes_mean) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, "P1", H, mk, "BASE", mean, mean - 6, mean + 6, 34.0))
    lo, c = _counts(pts)
    s.x("INSERT INTO prop_distributions VALUES (?,?,?,?,?,?,?)", (sid, "P1", "BASE", "PTS", 4000, lo, json.dumps(c)))
    s.commit()
    return sid


def _setup(tmp_path, n_games, v15_missing=(), late_v14=(), v14_run_delay=False):
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "s2627").mkdir(); (D / "odds").mkdir()
    E = sqlite3.connect(D / "odds" / "pregame_evals.db")
    E.execute("""CREATE TABLE evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT, team_side TEXT, player_id TEXT,
                 side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT, snapshot_id TEXT, snapshot_created_at TEXT,
                 p_model REAL, p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT, recorded_at TEXT)""")
    lines = []
    for i in range(n_games):
        gid = f"G{i:02d}"
        day = 2 + i // 10
        tip, created, cap = f"2026-12-{day:02d}T0{i % 10}:30:00+00:00", f"2026-12-{day:02d}T0{i % 10}:00:00+00:00", f"2026-12-{day:02d}T0{i % 10}:10:00+00:00"
        sid_c = _model(str(D / "live" / "prospective.db"), gid, tip, created, PROJ["CHAMPION"], logs=(i == 0))
        if v14_run_delay:              # stale earlier snapshot + the same-run one frozen 15 minutes after the Champion, after the quote
            _model(str(D / "live" / "shadow_STACK_V14_USAGE.db"), gid, tip, f"2026-12-{day:02d}T00:00:00+00:00" if i % 10 else f"2026-12-{day - 1:02d}T20:00:00+00:00", 5.0)
            _model(str(D / "live" / "shadow_STACK_V14_USAGE.db"), gid, tip, created.replace(":00:00+", ":15:00+"), PROJ["V14"])
        else:
            _model(str(D / "live" / "shadow_STACK_V14_USAGE.db"), gid, tip, tip if gid in late_v14 else created, PROJ["V14"])
        if gid not in v15_missing:
            _model(str(D / "live" / "shadow_STACK_V15_EST_RATES.db"), gid, tip, created, PROJ["V15"])
        lo, c = _counts(PROJ["CHAMPION"])
        pr = build([{"provider": "SYN", "book": "b", "kind": "PLAYER", "market": "PTS", "team_side": None, "player_id": "P1", "side": s_, "line": 19.5,
                     "price": -110, "captured_at": cap, "match_status": "MATCHED"} for s_ in ("over", "under")], None, {"P1": {"PTS": (lo, c)}}, CAL, {},
                   __import__("datetime").datetime.fromisoformat(cap), True, set(), False, {"P1": "Jugador Uno"}, {"P1"})
        p_over = next(r for r in pr if r["side"] == "over")["p_model"]
        for side, pm, pmo in (("over", p_over, 1 - p_over), ("under", 1 - p_over, p_over)):
            E.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (gid, tip, "SYN", "b", "PLAYER", "PTS", None, "P1", side, 19.5, -110, -110, cap, sid_c, created, pm, 0.0, pmo, None, None, cap))
            E.execute("INSERT INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",      # after tip: must be ignored
                      (gid, tip, "SYN", "b", "PLAYER", "PTS", None, "P1", side, 30.5, -110, -110, tip, sid_c, created, 0.01, 0.0, 0.99, None, None, tip))
        pl = [{"personId": 1, "played": "1", "statistics": {"minutes": "PT34M00.00S", "points": 22, "reboundsTotal": 5, "assists": 3,
                                                            "fieldGoalsAttempted": 18, "freeThrowsAttempted": 6}}]
        box = {"gameId": gid, "gameStatus": 3, "homeTeam": {"teamId": H, "score": 110, "players": pl}, "awayTeam": {"teamId": A, "score": 105, "players": []}}
        lines.append(json.dumps({"gameId": gid, "box": box}))
    E.commit(); E.close()
    with gzip.open(D / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write("\n".join(lines) + "\n")
    return str(D)


def test_same_observations_paired_and_pending_until_30_games(tmp_path):
    r = TW.evaluate(_setup(tmp_path / "a", 6), cal=CAL)
    assert r["games"] == 6 and r["status"] == "PENDING" and r["games_needed"] == 24
    p = r["accuracy"]["PTS"]
    assert p["models"]["CHAMPION"]["bias"] == pytest.approx(-4) and p["models"]["V14"]["bias"] == pytest.approx(-1)
    assert p["paired"]["V14-CHAMPION"]["verdict"] == "PENDING"
    r = TW.evaluate(_setup(tmp_path / "b", 31), cal=CAL)
    assert r["status"] == "OK"
    assert r["accuracy"]["PTS"]["paired"]["V14-CHAMPION"]["verdict"] == "IMPROVES"
    assert r["accuracy"]["PTS"]["paired"]["V15-V14"]["verdict"] == "WORSENS"          # V15 20 vs V14 21, real 22


def test_game_missing_a_model_or_frozen_after_tip_is_excluded(tmp_path):
    r = TW.evaluate(_setup(tmp_path, 6, v15_missing={"G01"}, late_v14={"G02"}), cal=CAL)
    assert r["games"] == 4                                    # every model must have a snapshot created before tip


def test_lines_use_the_page_chain_and_ignore_quotes_after_tip(tmp_path):
    r = TW.evaluate(_setup(tmp_path, 6), cal=CAL)
    L = r["lines"]
    assert L["instances_shown"] == 6                          # the 30.5 quotes captured at tip never count
    assert L["integrity"]["champion_recomputed_vs_stored_max_abs"] == pytest.approx(0, abs=1e-9)
    m = L["markets"]["PTS"]["models"]
    assert m["CHAMPION"]["under_favoured"] == 1.0 and m["V14"]["over_favoured"] == 1.0
    assert m["V14"]["real_over_rate"] == 1.0 and m["V14"]["brier"] < m["CHAMPION"]["brier"]
    assert m["V14"]["roi_favoured_side"] == pytest.approx(100 / 110, abs=1e-3)       # won every favoured Over at -110
    assert m["CHAMPION"]["proj_minus_line"] == pytest.approx(-1.5)


def test_top_scorers_rank_is_pregame_and_rows_only_in_private_detail(tmp_path):
    D = _setup(tmp_path, 6)
    pub = TW.evaluate(D, cal=CAL)
    assert "rows" not in pub["top_scorers"]                   # the public report never carries per-player lines
    assert pub["top_scorers"]["players_games"] == 6           # P1 ranked T1 from games before each date only
    det = TW.evaluate(D, detail=True, cal=CAL)["top_scorers"]["rows"][0]
    assert det["line"] == 19.5 and det["actual"] == 22 and set(det["p_over"]) == {"CHAMPION", "V14", "V15"}
    assert det["p_over"]["V14"] > 0.5 > det["p_over"]["CHAMPION"]


def test_missing_model_is_pending():
    r = TW.evaluate("/nonexistent")
    assert r["status"] == "PENDING" and r["games"] == 0


def test_v15_fingerprint_tracks_estimated_games_champion_untouched():
    from tests.test_v29_est_rates import _league, D_
    from nba_platform.sim.rates import OpportunityRates
    L, G = _league()
    a = OpportunityRates(L, G, D_, RatesConfig(pbp_estimate=True))
    b = OpportunityRates(L, G, D_, RatesConfig(pbp_estimate=True))
    b.estimated_games = b.estimated_games[:-1]
    assert a.fingerprint() != b.fingerprint()
    c = OpportunityRates(L, G, D_)
    assert c.estimated_games == [] and RatesConfig().digest() == "9de0a484995c0a49"


def test_shadow_scored_with_its_snapshot_from_the_same_refresh_run(tmp_path):
    m = TW.evaluate(_setup(tmp_path, 6, v14_run_delay=True), cal=CAL)["lines"]["markets"]["PTS"]["models"]
    assert m["V14"]["proj_minus_line"] == pytest.approx(21.0 - 19.5)          # not the stale 5-point snapshot


def test_v31_side_counts_pushes_players_and_private_observations(tmp_path):
    D = _setup(tmp_path, 6)
    r = TW.evaluate(D, cal=CAL)
    v14, ch = r["lines"]["markets"]["PTS"]["models"]["V14"], r["lines"]["markets"]["PTS"]["models"]["CHAMPION"]
    assert v14["sides"]["over"] == {"favoured": 6, "won": 6, "hit_rate": 1.0, "roi": pytest.approx(100 / 110, abs=1e-3)}
    assert ch["sides"]["under"]["favoured"] == 6 and ch["sides"]["under"]["won"] == 0      # Unders lost: the star beat the line
    assert ch["pushes"] == 0 and ch["players"] == 1 and ch["games_settled"] == 6
    assert "PTS_T1" in r["lines"]["markets"] and r["players_evaluated"] == 1 and r["player_games"] == 6
    assert "observations" not in r                                                        # per-player rows only in the private audit
    o = TW.evaluate(D, detail=True, cal=CAL)["observations"][0]
    assert o["actual"]["PTS"] == 22 and o["proj"]["V14"]["PTS"] == 21.0 and "status" in o["pregame"]
    assert o["lines"]["PTS"]["line"] == 19.5 and "_shown" not in TW.evaluate(D, cal=CAL)["lines"]
