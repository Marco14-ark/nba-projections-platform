"""One prospective cycle from an already-captured browser bundle (no network needed here).
  python scripts/prospective_cycle.py CAPTURE.json [--no-forecast] [--no-shadow] [--urgent]
CAPTURE = {"captured_at", "injury_pdf_url", "injury_pdf_b64", "schedule", "pregame_box", "finals": [ {gameId, actions, box} ]}
Steps: 1 append new finals to the archive (newline-safe, de-duplicated)  2 rebuild 2026-27 frames, segments,
garbage time  3 settle PUBLISHED distributions (champion DB and shadow DB separately)  4 freeze new
snapshots (champion = PROSPECTIVE; challenger = SHADOW, separate DB). Categories are never mixed."""
import gzip, json, os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
import pandas as pd
from nba_platform.sources.cdn_jsonl import build_frames
from nba_platform.minutes.garbage import game_garbage

cap_path = sys.argv[1]
C = json.load(open(cap_path))
log = {"capture": cap_path, "captured_at": C["captured_at"]}
arch = os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
# 1) archive append: rewrite whole file (atomic) so a missing trailing newline can never glue records
raw = gzip.open(arch, "rt").read() if os.path.exists(arch) else ""
recs = [json.loads(l) for l in raw.split("\n") if l.strip()]
have = {r["gameId"] for r in recs}
dups = len(recs) - len(have)
new = [g for g in C.get("finals", []) if int(g["box"].get("gameStatus", 0)) == 3 and g["gameId"] not in have]
if new:
    with gzip.open(arch + ".tmp", "wt") as f:
        for r in recs + new:
            f.write(json.dumps(r) + "\n")
    os.replace(arch + ".tmp", arch)
log["archive"] = {"before": len(recs), "added": len(new), "duplicates_in_archive": dups}
# data-quality log (append-only): what this cycle's forecasts can know. stats_through = tip date (UTC) of the newest
# official final in the archive; source = FULL | BROWSER_CAPTURE | DEGRADED (written by fetch_capture.py / inbox.py)
_ds = os.path.join(D, "live", "data_source.json")
_src = json.load(open(_ds)) if os.path.exists(_ds) else {"state": "FULL"}
_last = max((r["box"].get("gameTimeUTC", "") for r in recs + new), default="")
with open(os.path.join(D, "live", "data_quality_log.jsonl"), "a") as _f:
    _f.write(json.dumps({"at": C["captured_at"] if _src.get("state") != "DEGRADED" else _src.get("at", C["captured_at"]),
                         "cycle_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                         "state": _src.get("state", "FULL"), "stats_through_utc": _last,
                         "schedule_captured_at": C.get("schedule_captured_at") or C["captured_at"],
                         "schedule_verified_at": C.get("schedule_verified_at"),
                         "schedule_check": {gid: v["state"] for gid, v in ((C.get("schedule_check") or {}).get("games") or {}).items()},
                         "schedule_sources": {k: v.get("error") or "OK" for k, v in ((C.get("schedule_check") or {}).get("sources") or {}).items()}}) + "\n")
# live scores (display only, timestamped; not a model input)
json.dump({"captured_at": C["captured_at"], "games": C.get("live", {})},
          open(os.path.join(D, "live", "live_scores.json"), "w"))
# 2) frames
G3, L3, B3, S3 = build_frames(arch)
G2, L2 = pd.read_pickle(f"{D}/real_games_v2.pkl"), pd.read_pickle(f"{D}/real_logs_v2.pkl")
pd.concat([G2, G3], ignore_index=True).to_pickle(f"{D}/real_games_v3.pkl")
pd.concat([L2, L3], ignore_index=True).to_pickle(f"{D}/real_logs_v3.pkl")
S3.to_pickle(f"{D}/cdnnba_2026_segments.pkl")
gb = pd.concat([game_garbage(pd.read_pickle(f"{D}/cdnnba_{y}_segments.pkl")) for y in ("2024", "2025", "2026")])
gb.to_pickle(f"{D}/garbage_by_game.pkl")
log["frames"] = {"games_2026_27": int(len(G3)), "garbage_rows": int(len(gb))}
py = sys.executable
# 3) settlement (published distributions only), each category in its own DB
dbs = {"PROSPECTIVE": os.path.join(D, "live", "prospective.db")}
SHADOWS = {"STACK_V3_SIGMA": {"sigma_dof_correct": True, "sigma_dof_scope": "starters"},
           "STACK_V4_BLOWOUT": {"blowout_feature": "garbage", "dnp_garbage": True},
           "STACK_V5_PACE": {},
           "STACK_V6_MINROLE": {"start_mix": True},
           "STACK_V9_COHERENT": {},                            # V11 MIN_V3_COHERENT: rotation script and final score coherent
           "STACK_V8_TEAMVAR": {},                             # V11 SHOT_V3_TEAMVAR: team-game opportunity shocks
           # V19 MIN_V4_ROLE_NOW challenger (shadow only, never auto-promoted): minutes from CURRENT role -
           # shorter memory, absences counted from the last 5 team games, unconfirmed starters drawn per
           # simulation, residual minutes follow expected role, return-from-absence by games missed,
           # contextual bench DNP risk
           "STACK_V10_MINUTES": {"half_life_games": 6.0, "absent_recent_games": 5, "start_mix": True,
                                 "proj_weight": "var_role", "return_model": "role_decay", "dnp_context_buckets": True},
           # V23 challenger (shadow only): Champion model + provider-REPORTED pregame fives (Highlightly /lineups)
           # as the lineup input; measures whether reported lineups reduce minutes/opportunity errors
           "STACK_V12_LINEUPS": {},
           # V23 STARTER_V2 challenger (shadow only): start score blended with the start share of the last 5 games
           # active for the team; minutes model otherwise identical to the Champion
           "STACK_V11_STARTERS": {"start_recent_games": 5},
           # V24 TOTALS challenger (shadow only): scoring environment from the league's last 50 games, shrunk with
           # 10 games (champion: season-to-date, 60). Backtest on 101 prospective games: total MAE 16.27 -> 16.02,
           # bias +4.1 -> +4.0 (late Nov +7.7 -> +6.3). Modest; prospective evaluation decides.
           "STACK_V13_TOTALS": {},
           # V29 USAGE_V2 challenger (shadow only, never auto-promoted): usage prior k_use 150 -> 50 and a usage-only
           # recency half-life of 20 games. Fixes the measured compression of high-volume players' usage (walk-forward
           # holdout, 395 games: top-30 volume players PTS bias -1.63 -> -1.15, PTS CRPS -0.015 [-0.020, -0.010]).
           "STACK_V14_USAGE": {},
           # V28/V29 EST_RATES challenger (shadow only): play-by-play fields of verified recent games estimated from their
           # box score (nba_platform/sim/pbp_estimate.py) so the rates are not frozen at the last official play-by-play.
           # Walk-forward: matches rates fitted on full official data; beats stale rates (CRPS -0.007/-0.020/-0.035 at 7/14/21 days).
           "STACK_V15_EST_RATES": {},
           # V41 rule A2 (pre-registered prospective test): the five from the start share of the last 5 active games,
           # weights 0.8^k; a confirmed official five still wins (expected_starters). Rates, joint model: Champion.
           "STACK_V16_A2_STARTERS": {"start_recent_games": 5, "start_recent_weight": 1.0, "start_recent_decay": 0.8},
           "STACK_V17_BOX_VOLUME": {},                         # V44: champion minutes; rates below (box_volume)
           # V50 ROLE_PRIOR challenger (shadow only, pre-registered vs V14): V14 rates + every player rate shrunk toward
           # the mean of his pre-game minutes band instead of the league mean (bench usage/shooting were inflated).
           # Walk-forward, 254 games: PTS MAE -0.009 [-0.016, -0.001], FGA/FTA/AST better, 3PA +0.0015. Champion minutes.
           "STACK_V18_ROLE": {},
           # V51 V18-B challenger (shadow only, pre-registered vs V14): V18 but the 3-point share of FGA keeps the LEAGUE
           # prior (V18 regressed 3PA). Full Monte Carlo walk-forward, exploratory 254 games (selection rule passed) and
           # 2025-26 holdout 209 games: PTS MAE -0.017..-0.029, 3PA no longer worse. Champion minutes.
           # V57 start_floor: a regular starter is not benched because one more teammate is out. Walk-forward, team-games where
           # the five changes: minutes MAE 7.45 -> 5.67 [-2.76, -0.79] of the players moved, PRA CRPS -0.11 [-0.22, -0.01] (all).
           "STACK_V18B_ROLE": {"start_floor": True, "start_mix": True, "start_mix_power": 4.0}}     # V57, V58
sys.path.insert(0, os.path.join(ROOT, "scripts", "ci"))
from urgent import MAIN_STACK, active_shadows, freeze_order, urgent_shadows  # noqa: E402
SHADOW_ARGS = {"STACK_V12_LINEUPS": ["--reported-lineups", os.path.join(D, "live", "lineups_reported.json")],
               # V56: official absences / trades the base inputs do not use (main model only; never the Champion)
               MAIN_STACK: ["--availability-evidence", os.path.join(D, "live", "transactions.json")]}
SHADOW_RATES = {"STACK_V5_PACE": {"pace_norm": "team_mean"},
                "STACK_V13_TOTALS": {"env_recent_games": 50, "k_env_games": 10.0},
                "STACK_V14_USAGE": {"k_use": 50.0, "hl_use_games": 20.0},
                "STACK_V15_EST_RATES": {"pbp_estimate": True},
                "STACK_V17_BOX_VOLUME": {"box_volume": True},
                "STACK_V18_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True},
                "STACK_V18B_ROLE": {"k_use": 50.0, "hl_use_games": 20.0, "role_prior": True, "role_prior_league": "p3",
                                    "use_gamma": 1.062, "use_gamma_miss": 0.116}}     # V44: verified boxes feed volume components only     # V9: pace without double-counted environment
SHADOW_JOINT = {"STACK_V9_COHERENT": {"script_coherent_sd": 8.0},
                "STACK_V8_TEAMVAR": {"team_use_sd": 0.0415, "team_tov_sd": 0.0612, "team_trip_sd": 0.0686}}
# V42 fast path: Champion first, then the shadows under an active prospective test, then the rest. When a game tips
# within URGENT_MIN minutes (--urgent, decided by scripts/ci/urgent.py) finals are settled AFTER the snapshots are
# frozen, so the pregame freeze is not delayed. Snapshot timestamps are always the real wall clock.
URGENT = "--urgent" in sys.argv
log["urgent"] = URGENT
if "--no-shadow" not in sys.argv:
    for name in active_shadows(freeze_order(SHADOWS)):          # V56: concluded shadows are no longer frozen (see urgent.py)
        dbs["SHADOW:" + name] = os.path.join(D, "live", f"shadow_{name}.db")
log["settle"], log["timing_s"] = {}, {}


def settle_all():
    import time
    t0 = time.time()
    for cat, db in dbs.items():
        if not os.path.exists(db):
            continue
        r = subprocess.run([py, os.path.join(ROOT, "scripts/settle_finals.py"), arch, db], capture_output=True, text=True)
        log["settle"][cat] = r.stdout[-1500:] if r.returncode == 0 else "FAILED " + r.stderr[-800:]
    log["timing_s"]["settle_all"] = round(time.time() - t0, 1)


if not URGENT:
    settle_all()
# 4) freeze new snapshots
if "--no-forecast" not in sys.argv:
    bundle = {k: C.get(k) for k in ("captured_at", "injury_pdf_url", "injury_pdf_b64", "schedule", "pregame_box", "rosters", "source", "degraded", "schedule_captured_at", "rosters_captured_at")}
    bp = os.path.join(D, "live", "bundle_" + C["captured_at"][:16].replace(":", "").replace("-", "") + ".json")
    json.dump(bundle, open(bp, "w"))
    runs = {"PROSPECTIVE": [bp, dbs["PROSPECTIVE"]]}
    keep = set(urgent_shadows(SHADOWS)) if URGENT else None
    log["shadows_deferred"] = sorted(set(active_shadows(SHADOWS)) - keep) if URGENT else []
    for cat, db in dbs.items():
        if cat.startswith("SHADOW:"):
            name = cat.split(":", 1)[1]
            if keep is not None and name not in keep:
                continue                       # V44: deferred to the next (non-urgent) run
            runs[cat] = [bp, db, "--stack", name, "--minutes-cfg", json.dumps(SHADOWS[name]),
                         "--rates-cfg", json.dumps(SHADOW_RATES.get(name, {})),
                         "--joint-cfg", json.dumps(SHADOW_JOINT.get(name, {}))] + SHADOW_ARGS.get(name, [])
    log["forecast"] = {}
    import time as _time
    # V54: the main model V18-B is frozen FIRST (same bundle = same information as the Champion), then the Champion
    _main = "SHADOW:" + MAIN_STACK
    if _main in runs:
        runs = {_main: runs[_main], **{k: v for k, v in runs.items() if k != _main}}
    log["freeze_order"] = list(runs)
    # V59: every model has its own process and its own database, so they run at the same time (they used to wait in line)
    from concurrent.futures import ThreadPoolExecutor

    def _freeze(args):
        _t0 = _time.time()
        r = subprocess.run([py, os.path.join(ROOT, "scripts/live_forecast.py"), *args], capture_output=True, text=True,
                           env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
        return r, round(_time.time() - _t0, 1)
    with ThreadPoolExecutor(4) as _ex:
        _res = {cat: _ex.submit(_freeze, args) for cat, args in runs.items()}
    for cat in runs:
        r, log["timing_s"][cat] = _res[cat].result()
        log["forecast"][cat] = r.stdout[-2500:] if r.returncode == 0 else "FAILED " + r.stderr[-1500:]
        if r.returncode == 0 and "FAILED:" in r.stderr:      # per-game refresh tracebacks (game failed, slate continued)
            log.setdefault("refresh_errors", {})[cat] = r.stderr[r.stderr.find("refresh "):][:4000]
if URGENT:
    settle_all()
print(json.dumps(log, indent=1, default=str))
