"""V25 prospective challenger evaluation: pairwise vs the Champion, prospective period only, evidence status."""
import gzip, json, os

from nba_platform.db.store import Store
from nba_platform.results import prospective_eval as PE
from nba_platform.sources.teams import TEAMS

H, A = TEAMS[0][0], TEAMS[1][0]


def _model(path, gid, tip, created, minutes, pts, total, pace_eff=None):
    s = Store(path)
    for t in TEAMS:
        s.upsert_team(*t)
    s.upsert_game({"game_id": gid, "season": "2026-27", "game_date_et": tip[:10], "tip_utc": tip, "home_team_id": H, "away_team_id": A, "status": 3})
    sid = f"{gid}:{created}"
    ctx = {"scenarios": {"home": [{"name": "BASE", "prob": 1.0, "starters": ["P1", "P2", "P3", "P4", "P5"]}],
                         "away": [{"name": "BASE", "prob": 1.0, "starters": ["P11", "P12", "P13", "P14", "P15"]}]}}
    s.x("INSERT INTO forecast_snapshots (snapshot_id, game_id, refresh_window, created_at, model_name, model_version, input_hash, hashes, flag, context, seed, n_sims) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (sid, gid, "30M", created, "m", "v", "h", "{}", "OK", json.dumps(ctx), 1, 10))
    s.x("INSERT INTO prop_forecasts (snapshot_id, player_id, team_id, market, scenario, mean, p10, p90, minutes_mean) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, "P1", H, "PTS", "BASE", pts, pts - 8, pts + 8, minutes))
    s.x("INSERT INTO minutes_forecasts (snapshot_id, player_id, team_id, scenario, mean, p10, p90) VALUES (?,?,?,?,?,?,?)",
        (sid, "P1", H, "BASE", minutes, minutes - 6, minutes + 6))
    meta = {"pace_eff": pace_eff} if pace_eff else {}
    pay = {"BASE": {"markets": {"projected_home": total / 2 + 2, "projected_away": total / 2 - 2, "p_home_win": 0.6,
                                "margin": {"p10": -10, "p25": -3, "p75": 8, "p90": 14}, "total": {"p10": total - 20, "p25": total - 9, "p75": total + 9, "p90": total + 20}}, "sim_meta": meta}}
    s.x("INSERT INTO game_market_forecasts VALUES (?,?)", (sid, json.dumps(pay)))
    s.commit()


def _setup(tmp_path, n_games, ch_total, ch_minutes, champ_created="2026-12-01T20:00:00+00:00", ch_created="2026-12-01T20:00:00+00:00",
           month_day=("12", 2)):
    D = tmp_path / "data"; (D / "live").mkdir(parents=True); (D / "s2627").mkdir()
    lines = []
    for i in range(n_games):
        gid, tip = f"G{i:02d}", f"2026-{month_day[0]}-{month_day[1] + i // 10:02d}T0{i % 10}:00:00+00:00"
        _model(str(D / "live" / "prospective.db"), gid, tip, champ_created, 30.0, 20.0, 230.0,
               {"poss_mean": 100.0, "ppp_home_mean": 1.15, "ppp_away_mean": 1.15, "points_total_mean": 230.0})
        _model(str(D / "live" / "shadow_STACK_V13_TOTALS.db"), gid, tip, ch_created, ch_minutes, 20.0, ch_total)
        pl = [{"personId": 1, "played": "1", "starter": "1", "statistics": {"minutes": "PT32M00.00S", "points": 22, "reboundsTotal": 5, "assists": 3,
                                                                              "fieldGoalsAttempted": 80, "freeThrowsAttempted": 25, "reboundsOffensive": 10, "turnovers": 13}}]
        box = {"gameId": gid, "gameStatus": 3, "homeTeam": {"teamId": H, "score": 110, "players": pl},
               "awayTeam": {"teamId": A, "score": 105, "players": [{**pl[0], "personId": 11}]}}
        lines.append(json.dumps({"gameId": gid, "box": box}))
    with gzip.open(D / "s2627" / "nba_2026_27_pbp_box.jsonl.gz", "wt") as f:
        f.write("\n".join(lines) + "\n")
    return str(D)


def test_pairwise_prospective_improvement_and_needed_games(tmp_path):
    D = _setup(tmp_path, 32, ch_total=218.0, ch_minutes=31.0)          # real total 215: challenger much closer
    r = PE.evaluate(D)["challengers"]["STACK_V13_TOTALS"]
    t = r["metrics"]["TOTAL"]
    assert t["games"] == 32 and t["status"] == "IMPROVES" and t["games_needed"] == 0
    assert t["champion"]["bias"] > t["challenger"]["bias"] > 0
    assert r["metrics"]["MIN"]["challenger"]["mae"] < r["metrics"]["MIN"]["champion"]["mae"]
    assert PE.evaluate(D)["challengers"]["STACK_V11_STARTERS"]["status"] == "NOT RUNNING"     # pairs never require other challengers


def test_small_sample_is_insufficient_and_backtest_period_excluded(tmp_path):
    D = _setup(tmp_path / "a", 6, ch_total=218.0, ch_minutes=31.0)
    t = PE.evaluate(D)["challengers"]["STACK_V13_TOTALS"]["metrics"]["TOTAL"]
    assert t["status"] == "INSUFFICIENT SAMPLE" and t["games_needed"] == 24
    # games that tipped before the challenger existed are not prospective for it
    D2 = _setup(tmp_path / "b", 6, ch_total=218.0, ch_minutes=31.0, ch_created="2026-12-09T00:00:00+00:00")
    assert PE.evaluate(D2)["challengers"]["STACK_V13_TOTALS"]["games_considered"] == 0


def test_pace_vs_efficiency_uses_stored_projection_and_validated_estimate(tmp_path):
    D = _setup(tmp_path, 3, ch_total=218.0, ch_minutes=31.0)
    pe = PE.evaluate(D)["pace_vs_efficiency"]
    r = pe["rows"][0]
    assert r["poss_source"] == "estimación box (validada)" and r["poss_real"] == 80 + 0.44 * 25 - 10 + 13
    assert abs(r["pace_part"] + r["eff_part"] - r["total_err"]) < 1e-6           # exact split when total = poss x ppp


def test_daily_reports_are_never_overwritten(tmp_path, monkeypatch):
    import importlib.util, glob
    D = _setup(tmp_path, 3, ch_total=218.0, ch_minutes=31.0, champ_created="2026-11-20T20:00:00+00:00",
               ch_created="2026-11-20T20:00:00+00:00", month_day=("11", 25))
    monkeypatch.setenv("NBA_DATA_DIR", D)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    import sys
    sys.path.insert(0, os.path.join(root, "scripts", "eval"))
    spec = importlib.util.spec_from_file_location("dr", os.path.join(root, "scripts", "eval", "daily_report.py"))
    dr = importlib.util.module_from_spec(spec); spec.loader.exec_module(dr)
    dr.D = D
    for mod in ("performance_report", "starters_audit"):
        if mod in sys.modules:
            sys.modules[mod].D = D
    out = str(tmp_path / "reports")
    first = dr.main(out, days=40)
    assert first and dr.main(out, days=40) == []                       # unchanged facts: no new file
    f = os.path.join(out, first[0])
    before = open(f).read()
    rep = json.load(open(f)); rep["content_sha256"] = "changed-facts"; json.dump(rep, open(f, "w"))   # pretend the date got new data
    again = dr.main(out, days=40)
    assert any(x.endswith(".r2.json") for x in again)                  # a revision file, the original stays
    assert json.load(open(f))["content_sha256"] == "changed-facts" and len(glob.glob(os.path.join(out, "2*.json"))) == len(first) + len(again)
