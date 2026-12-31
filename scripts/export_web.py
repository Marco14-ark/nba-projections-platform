"""Public API export: precomputed, read-only JSON for the web platform.

Reads ONLY stored results (prospective.db, shadow DBs, registry, archived logs). Never runs the model,
never alters a snapshot. Every number comes from a frozen pre-tip snapshot or an official result.
  python scripts/export_web.py OUT_DIR [--days 3]
Writes: meta.json, slate.json, games/<gid>.json, players/index.json, players/<pid>.json, results.json
Private fields are never exported (no account data, no file paths, no input payloads)."""
import glob
import json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np, pandas as pd
from nba_platform.core.timeutil import ET
from nba_platform.sim.calibration_v2 import apply_production
from nba_platform.sources.teams import TEAMS
from nba_platform.sources.cup import classify as cup_classify
from nba_platform.odds import evaluate as odds_eval
from nba_platform.injuries import impact as inj_impact
from nba_platform.odds.store import OddsStore
from nba_platform.odds import rank as odds_rank
from nba_platform.roster.validate import RosterBook, check_game as roster_check
from nba_platform.reliability import engine as REL
from nba_platform.reliability.scenario_impact import scenario_impact
from nba_platform.results.changes import projection_changes
from nba_platform.sim.conditional import given_played, summary as cond_summary

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
OUT = sys.argv[1]
DAYS = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 3
NOW = datetime.now(timezone.utc)
TEAM = {t[0]: {"id": t[0], "tri": t[1], "city": t[2], "name": t[3]} for t in TEAMS}
TEAM_ID_BY_TRI = {t[1]: t[0] for t in TEAMS}
CAL = json.load(open(os.path.join(ROOT, "models/calibration_beta_mkt.json")))
REG = json.load(open(os.path.join(ROOT, "models/registry.json")))
PR = json.load(open(os.path.join(ROOT, "models/play_rates_hist.json")))
MARKETS = ("PTS", "REB", "AST", "3PM", "PRA", "PR", "PA", "RA", "FGA", "FGM", "3PA")
os.makedirs(os.path.join(OUT, "games"), exist_ok=True)
os.makedirs(os.path.join(OUT, "players"), exist_ok=True)


def r(x, k=2):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), k)


def american(p):
    if p is None or p <= 0 or p >= 1:
        return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


def _dt(x):
    t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def db(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


# V44: EXPORT_STACK=<shadow> exports that shadow's frozen snapshots instead (read-only: no ledger writes); the public site
# shows it next to the Champion (scripts/merge_display.py). Unset = the Champion, exactly as before.
EXPORT_STACK = os.environ.get("EXPORT_STACK", "").strip()
EXPORT_DB = os.path.join(D, "live", f"shadow_{EXPORT_STACK}.db") if EXPORT_STACK else os.path.join(D, "live", "prospective.db")
c = db(EXPORT_DB)
names = {x["player_id"]: dict(x) for x in c.execute("SELECT player_id, full_name, first_name, last_name, position FROM players")}
if EXPORT_STACK:                                          # V56: a shadow only stores the players it has met; the Champion's database has them all
    _pc = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    _pc.row_factory = sqlite3.Row
    names = {**{x["player_id"]: dict(x) for x in _pc.execute("SELECT player_id, full_name, first_name, last_name, position FROM players")}, **names}
    _pc.close()


def pname(pid):
    n = names.get(pid)
    return n["full_name"] if n and n["full_name"] else pid


def cond_text(cond):
    return [{"player_id": p, "player": pname(p), "state": s} for p, s in cond.items()]


# ------------------------------------------------------------------ games in scope
today_et = NOW.astimezone(ET).date()
dates = [(today_et + timedelta(days=i)).isoformat() for i in range(-1, DAYS)]
games = [dict(g) for g in c.execute(
    f"SELECT * FROM games WHERE game_date_et IN ({','.join('?' * len(dates))}) ORDER BY tip_utc", dates)]
_ONLY = {x for x in os.environ.get("EXPORT_GAMES", "").split(",") if x}          # V59 fast lane: only these games
if _ONLY:
    games = [g for g in games if g["game_id"] in _ONLY]
slate, player_refs = [], defaultdict(list)
logs = pd.read_pickle(os.path.join(D, "real_logs_v3.pkl"))
season = logs[logs.game_date_et >= "2026-10-01"]
last_team = season.sort_values("game_date_et").groupby("player_id").team_id.last().to_dict()
from nba_platform.roster.transactions import pending_trades as _pending_trades, verify as _verify_moves
_tp = os.path.join(D, "live", "transactions.json")
TX = json.load(open(_tp)) if os.path.exists(_tp) else None
if TX:
    TX["events"] = _verify_moves(TX["events"])
PENDING_TRADES = _pending_trades((TX or {}).get("events") or [], last_team, NOW.date().isoformat())
integrity = {"team_mismatch": [], "post_tip_snapshot": 0, "coherence_max_gap": 0.0}
# ------------------------------------------------------------------ official roster evidence (by NBA personId)
BOOK = RosterBook()
ROSTER_AT, ROSTER_N = None, 0
for f_ in sorted(glob.glob(os.path.join(D, "live", "bundle_*.json")), reverse=True):
    b_ = json.load(open(f_))
    if b_.get("rosters"):
        _t = b_.get("rosters_captured_at")
        if _t and b_.get("source") == "CLOUD_DEGRADED" and _t == b_.get("captured_at"):
            _t = None                                   # V16 bug signature: a degraded copy stamped with its own time
        ROSTER_AT = _t or (b_["captured_at"] if b_.get("source") != "CLOUD_DEGRADED" else None)
        if ROSTER_AT is None and os.path.exists(os.path.join(D, "live", "data_quality_log.jsonl")):
            ROSTER_AT = max((x["at"] for x in map(json.loads, filter(str.strip, open(os.path.join(D, "live", "data_quality_log.jsonl"))))
                             if x.get("state") in ("FULL", "BROWSER_CAPTURE")), default=None)
        for rr in b_["rosters"]:
            BOOK.add(f"P{rr['PLAYER_ID']}", rr["TeamID"], ROSTER_AT, "ROSTER")
        ROSTER_N = len(b_["rosters"])
        break
for r_ in c.execute("""SELECT player_id, team_id, COALESCE(report_ts, observed_at) t FROM injury_status
                       WHERE origin='OFFICIAL' AND team_id IS NOT NULL"""):
    BOOK.add(r_["player_id"], r_["team_id"], r_["t"], "INJURY")
_tip = {g_["game_id"]: g_["tip_utc"] for g_ in c.execute("SELECT game_id, tip_utc FROM games")}
# V56: a box lists the whole roster (inactives too), so a traded player who has not debuted is already official evidence
for r_ in season.sort_values("game_date_et").groupby("player_id").tail(1).itertuples():
    BOOK.add(r_.player_id, r_.team_id, _tip.get(r_.game_id) or f"{r_.game_date_et}T23:00:00+00:00", "BOX")
# V56: newest official box of each team = date its full roster was last verified (stats.nba.com refuses the runner)
TEAM_BOX_AT = {}
for r_ in season.drop_duplicates(["team_id", "game_id"]).itertuples():
    TEAM_BOX_AT[r_.team_id] = max(TEAM_BOX_AT.get(r_.team_id, ""), _tip.get(r_.game_id) or f"{r_.game_date_et}T23:00:00+00:00")


def roster_verified_at(*tids):
    return min(max(x for x in (ROSTER_AT or "", TEAM_BOX_AT.get(t, "")) if x is not None) for t in tids) or None


MOVES = {pid: mv for pid in list(BOOK.evidence) if (mv := BOOK.movement(pid))}
# ------------------------------------------------------------------ sportsbook odds (real captures only)
ODDS_DB = os.path.join(D, "odds", "odds.db")
ODDS_STATUS = json.load(open(os.path.join(D, "odds", "odds_status.json"))) if os.path.exists(os.path.join(D, "odds", "odds_status.json")) else None
GATE = json.load(open(os.path.join(D, "odds", "market_gate.json"))) if os.path.exists(os.path.join(D, "odds", "market_gate.json")) else {}
odds_store = OddsStore(ODDS_DB) if os.path.exists(ODDS_DB) else None
CAL_PARAMS = {"markets": {k: {x: v[x] for x in ("a", "b", "c")} for k, v in CAL["markets"].items()}, "eps": 1e-4}
opportunities = []
# per-cycle data-quality log (prospective_cycle.py): matched to each snapshot by creation time
DQ = []
if os.path.exists(os.path.join(D, "live", "data_quality_log.jsonl")):
    DQ = sorted((json.loads(l) for l in open(os.path.join(D, "live", "data_quality_log.jsonl")) if l.strip()), key=lambda x: x["cycle_at"])


_V15 = {}


def stats_impact(g, snap):
    """V39: how much the recent games the Champion's rates lack would move THIS game's projections. STACK_V15_EST_RATES
    is the Champion plus rates estimated from the verified box scores of those games (same minutes engine), frozen in
    the same refresh run; the per-player difference measures the impact of the missing data. Read-only, never shown
    as a forecast, nothing promoted."""
    try:
        from nba_platform.results.three_way import Model
        if "m" not in _V15:
            p_ = os.path.join(D, "live", "shadow_STACK_V15_EST_RATES.db")
            _V15["m"] = Model(sqlite3.connect(f"file:{p_}?mode=ro", uri=True)) if os.path.exists(p_) else None
            _V15["c"] = Model(c)
        mv, mc = _V15["m"], _V15["c"]
        if mv is None:
            return None
        sid = mv.same_run(g["game_id"], snap["created_at"], snap["refresh_window"], g["tip_utc"], min(NOW.isoformat(), g["tip_utc"]))
        if not sid:
            return None
        pc, pv = mc.proj(snap["snapshot_id"])[0], mv.proj(sid)[0]
        rows = []
        for (pid, mk), (mean, *_ ) in pc.items():
            if mk == "PTS" and (pid, "PTS") in pv and mean is not None and pv[(pid, "PTS")][0] is not None:
                d = {k: (pv.get((pid, k)) or (None,))[0] - (pc.get((pid, k)) or (None,))[0]
                     for k in ("PTS", "FGA", "3PA", "FTA", "MIN") if (pv.get((pid, k)) or (None,))[0] is not None and (pc.get((pid, k)) or (None,))[0] is not None}
                rows.append((pid, d))
        if not rows:
            return None
        ab = lambda k: [abs(d[k]) for _, d in rows if k in d]
        top = max(rows, key=lambda x: abs(x[1].get("PTS", 0)))
        return {"model": "STACK_V15_EST_RATES", "snapshot_created_at": mv.snaps and next((ca for ca, s_, _w in mv.snaps.get(g["game_id"], []) if s_ == sid), None),
                "players": len(rows), "mean_abs_pts": round(float(np.mean(ab("PTS"))), 2), "max_abs_pts": round(float(max(ab("PTS"))), 2),
                "max_player": pname(top[0]), "max_delta_pts": round(top[1].get("PTS", 0), 2),
                "n_over_1pt": sum(1 for x in ab("PTS") if x >= 1.0), "mean_abs_fga": round(float(np.mean(ab("FGA"))), 2) if ab("FGA") else None,
                "mean_abs_min": round(float(np.mean(ab("MIN"))), 2) if ab("MIN") else None}
    except Exception as e:                       # noqa: BLE001  (diagnostic only; never blocks the export)
        return {"error": f"{type(e).__name__}: {str(e)[:80]}"}


# V44: experimental projections shown NEXT TO the Champion (never instead of it). Each experiment is an existing shadow
# that froze a full joint simulation for the same game (props and game markets coherent inside that simulation); its
# snapshot of the same refresh run is used when there is one. Only pregame snapshots, only stored values, no adjustment.
EXPERIMENTS = [
    ("STACK_V15_EST_RATES", "Tasas actualizadas con los partidos recientes",
     "Uso, tiro, rebote y asistencia por posesión incluyen los partidos desde el 28 nov (box verificado; los campos de play-by-play se estiman). El Champion los descarta porque falta el play-by-play oficial.",
     "three_way:V15"),
    ("STACK_V14_USAGE", "Uso con más peso a la forma reciente",
     "La tasa de uso se encoge menos hacia la media y da más peso a los últimos 20 partidos.", "three_way:V14"),
    ("STACK_V13_TOTALS", "Entorno de liga reciente",
     "Ritmo y eficiencia de liga medidos en los últimos 50 partidos (V43: el Champion sobreestima el total en unos 4 puntos).", "none"),
    ("STACK_V17_BOX_VOLUME", "Volumen actualizado con los box verificados",
     "Uso, reparto de tiros, proporción de triples, rebotes, asistencias y ritmo incluyen los partidos desde el 28 nov; porcentajes de tiro, zonas y eficiencia siguen siendo los del Champion.",
     "v17"),
    ("STACK_V18_ROLE", "V14 + tasas encogidas por rol",
     "Uso y tiro de cada jugador se encogen hacia la media de jugadores con minutos parecidos (no hacia la media de la liga): corrige la anotación inflada de suplentes. Prueba prerregistrada contra V14.",
     "none"),
    ("STACK_V18B_ROLE", "V18 con proporción de triples de liga",
     "Igual que V18, pero la proporción de triples conserva el prior de la liga (V18 la empeoraba). Prueba prerregistrada contra V14.",
     "none"),
    ("STACK_V16_A2_STARTERS", "Titulares por titularidades recientes",
     "Cuando no hay quinteto confirmado, el quinteto se elige por la proporción de titularidades en los últimos 5 partidos.", "a2"),
]
if EXPORT_STACK:
    EXPERIMENTS = [("CHAMPION", "Champion (modelo validado, respaldo)",
                    "Modelo validado STACK_V2_ENV (huella de tasas 9de0a484995c0a49): tasas solo con partidos con play-by-play oficial.",
                    "champion")] + [e for e in EXPERIMENTS if e[0] != EXPORT_STACK]
_EXP = {}
EXP_MKTS = ("PTS", "REB", "AST", "3PM", "PRA", "MIN")


def _exp_status(kind):
    try:
        if kind.startswith("three_way:"):
            T = json.load(open(os.path.join(D, "live", "performance_report.json"))).get("three_way") or {}
            m = kind.split(":")[1]
            pts = (((T.get("accuracy") or {}).get("PTS") or {}).get("paired") or {}).get(f"{m}-CHAMPION") or {}
            return {"state": T.get("status") or "PENDING", "games": T.get("games"), "min_games": T.get("min_games"),
                    "pts_mae_diff": pts.get("diff"), "pts_ci95": pts.get("ci95")}
        if kind == "champion":
            return {"state": "CHAMPION_VALIDADO"}
        if kind == "v17":
            A = json.load(open(os.path.join(D, "live", "v17_compare.json")))
            pts = ((A.get("markets") or {}).get("PTS") or {})
            return {"state": A.get("status"), "games": A.get("games"), "min_games": 30, "pts_mae_diff": pts.get("diff"), "pts_ci95": pts.get("ci95")}
        if kind == "a2":
            A = json.load(open(os.path.join(D, "live", "a2_compare.json")))
            return {"state": A.get("status"), "games": A.get("games"), "min_games": 30}
    except Exception:                            # noqa: BLE001
        pass
    return {"state": "SIN_EVALUACION_EN_PAGINA"}


def experimental_compare(g, snap):
    """Champion vs each experiment for this game: per-player differences and game-market differences, both from frozen
    pregame snapshots. Returns [] when an experiment has no valid pregame snapshot (nothing is invented)."""
    from nba_platform.results.three_way import Model
    out = []
    try:
        if "c" not in _EXP:
            _EXP["c"] = Model(c)
            for name, *_ in EXPERIMENTS:
                p_ = os.path.join(D, "live", "prospective.db" if name == "CHAMPION" else f"shadow_{name}.db")
                _EXP[name] = Model(sqlite3.connect(f"file:{p_}?mode=ro", uri=True)) if os.path.exists(p_) else None
        mc = _EXP["c"]
        at = min(NOW.isoformat(), g["tip_utc"])
        pc = mc.proj(snap["snapshot_id"])[0]

        def gm(m, sid):
            row = m.c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
            if not row:
                return {}
            pl = json.loads(row[0])
            blk = (pl.get(m.label(sid)) or pl.get("MIX") or next(iter(pl.values()), {})) or {}
            k = blk.get("markets") or {}
            return {"p_home_win": k.get("p_home_win"), "projected_home": k.get("projected_home"), "projected_away": k.get("projected_away"),
                    "margin": (k.get("margin") or {}).get("mean"), "total": (k.get("total") or {}).get("mean"),
                    "fair_spread_home": k.get("model_fair_spread_home"), "fair_total": k.get("model_fair_total")}
        gc = gm(mc, snap["snapshot_id"])
        for name, title, why, kind in EXPERIMENTS:
            mv = _EXP.get(name)
            if mv is None:
                continue
            sid = mv.same_run(g["game_id"], snap["created_at"], snap["refresh_window"], g["tip_utc"], at)
            if not sid:
                continue
            created = next((ca for ca, s_, _w in mv.snaps.get(g["game_id"], []) if s_ == sid), None)
            if not created or created >= g["tip_utc"]:
                continue                          # only snapshots frozen before tip
            pv = mv.proj(sid)[0]
            rows = []
            for (pid, mk), (mean, *_ ) in pc.items():
                if mk != "PTS" or (pid, "PTS") not in pv:
                    continue
                d = {}
                for k in EXP_MKTS:
                    a_, b_ = (pc.get((pid, k)) or (None,))[0], (pv.get((pid, k)) or (None,))[0]
                    if a_ is not None and b_ is not None:
                        d[k] = [round(a_, 2), round(b_, 2)]
                if d:
                    rows.append({"player_id": pid, "player": pname(pid), **d})
            rows.sort(key=lambda x: -max(abs(v[1] - v[0]) for k, v in x.items() if k in EXP_MKTS and k != "MIN"))
            ge = gm(mv, sid)
            big = [r_ for r_ in rows if max(abs(v[1] - v[0]) for k, v in r_.items() if k in ("PTS", "REB", "AST", "3PM")) >= 0.25]
            out.append({"stack": name, "title": title, "what_changed": why, "label": "VALIDADO" if name == "CHAMPION" else "NO VALIDADA",
                        "validation": _exp_status(kind), "champion_snapshot_at": snap["created_at"], "experimental_snapshot_at": created,
                        "same_run": abs((_dt(created) - _dt(snap["created_at"])).total_seconds()) <= 30 * 60,
                        "players_compared": len(rows),
                        "mean_abs_pts_diff": round(float(np.mean([abs(r_["PTS"][1] - r_["PTS"][0]) for r_ in rows if "PTS" in r_])), 2) if rows else None,
                        "players": big[:15],
                        "game": {k: [gc.get(k), ge.get(k)] for k in gc if gc.get(k) is not None and ge.get(k) is not None}})
    except Exception as e:                       # noqa: BLE001  (display only; never blocks the export)
        return [{"error": f"{type(e).__name__}: {str(e)[:80]}"}]
    return out


def recent_start_five(avail, date, projmin, n=5, decay=0.8):
    """V41 second pregame opinion on the five (rule A2 of the V41 audit): start rate over each available player's last
    n games before this date (weights 0.8^k), ties by projected minutes. Used only to flag disagreement."""
    sc = {}
    for p in avail:
        rows = c.execute("SELECT started FROM player_game_logs WHERE player_id=? AND played=1 AND game_date_et < ? "
                         "ORDER BY game_date_et DESC LIMIT ?", (p, date, n)).fetchall()
        w = [decay ** k for k in range(len(rows))]
        sc[p] = (sum(wi * (r[0] or 0) for wi, r in zip(w, rows)) / sum(w) if rows else 0.0, projmin.get(p, 0.0))
    return set(sorted(avail, key=lambda p: (-sc[p][0], -sc[p][1]))[:5])


def freshness(g, snap, injury_captured, odds_last):
    """What the frozen forecast could know, stated plainly: newest official stats, injury report, forecast time,
    odds time, and whether either team has played games whose results were not in the data yet."""
    made = snap["created_at"]
    q = next((x for x in reversed(DQ) if x["cycle_at"] <= made or x["cycle_at"][:19] <= made[:19]), None)
    st_utc = (q or {}).get("stats_through_utc") or c.execute(
        "SELECT MAX(tip_utc) FROM games WHERE status=3 AND tip_utc < ?", (made,)).fetchone()[0]
    missing = {}
    # games either team has played (tipped before now, or before this game's tip) that the model's stats do not
    # contain: measured up to NOW, not up to the snapshot, so a re-checked old snapshot cannot hide them
    ref = min(NOW, _dt(g["tip_utc"])).isoformat()
    for side in ("home", "away"):
        tid = g[f"{side}_team_id"]
        n = c.execute("""SELECT COUNT(*) FROM games WHERE (home_team_id=? OR away_team_id=?) AND tip_utc > ? AND tip_utc < ?
                         AND game_id != ?""", (tid, tid, st_utc or "", ref, g["game_id"])).fetchone()[0]
        if n:
            missing[TEAM[tid]["tri"]] = n
    state = (q or {}).get("state") or "NOT_RECORDED"          # snapshots made before the quality log existed
    quality = "STALE_STATS" if missing else ("DEGRADED_INPUTS" if state == "DEGRADED" else "COMPLETE")
    # V27: the minutes / rotation model may have more recent games than the opportunity rates (verified alternate
    # boxes feed minutes, starters and inactives, not the play-by-play rates). Stated separately; the rule above is
    # unchanged: rates without the team's recent games keep the props in CAUTION.
    missing_min = {}
    for side in ("home", "away"):
        tid = g[f"{side}_team_id"]
        last_log = c.execute("""SELECT MAX(g2.tip_utc) FROM player_game_logs l JOIN games g2 ON g2.game_id=l.game_id
                                WHERE l.team_id=? AND g2.tip_utc < ?""", (tid, made)).fetchone()[0]
        n = c.execute("""SELECT COUNT(*) FROM games WHERE (home_team_id=? OR away_team_id=?) AND tip_utc > ? AND tip_utc < ?
                         AND game_id != ?""", (tid, tid, last_log or "", ref, g["game_id"])).fetchone()[0]
        if n:
            missing_min[TEAM[tid]["tri"]] = n
    return {"stats_through_utc": st_utc, "missing_games": missing, "missing_games_minutes_model": missing_min,
            "stats_impact": stats_impact(g, snap) if missing else None,
            # V40: the four data layers, kept apart (official / verified alternate / estimated / missing)
            "data_layers": {"official_verified_through": st_utc,
                            "alternate_verified_through": c.execute("SELECT MAX(g2.tip_utc) FROM player_game_logs l JOIN games g2 ON g2.game_id=l.game_id "
                                                                    "WHERE l.source IS NOT NULL AND g2.tip_utc < ?", (made,)).fetchone()[0],
                            "alternate_fields": ["minutes", "points", "rebounds", "assists", "FGA", "FGM", "3PA", "3PM", "FTA", "FTM", "turnovers"],
                            "estimated": ["usage and shot rates from verified boxes (V15 only; the Champion does not use them)"] if missing else [],
                            "missing": (["shot zones (rim / mid-range)", "on-court possessions per player"] if missing else [])
                            + [f"minutes of {n} game(s) of {t}" for t, n in missing_min.items()]},
            "minutes_model_through_utc": c.execute("SELECT MAX(g2.tip_utc) FROM player_game_logs l JOIN games g2 ON g2.game_id=l.game_id "
                                                   "WHERE g2.tip_utc < ?", (made,)).fetchone()[0],
            "injury_report_captured_at": injury_captured,
            "forecast_at": made, "odds_updated_at": odds_last, "data_state": state, "quality": quality,
            "schedule_captured_at": (q or {}).get("schedule_captured_at"),
            # V38: the stored schedule re-verified for THIS game against independent sources (same matching as the odds)
            # (latest check, not the one at snapshot time: whether the schedule is right is a fact about now)
            "schedule_verified_at": (DQ[-1] if DQ else {}).get("schedule_verified_at")
            if ((DQ[-1] if DQ else {}).get("schedule_check") or {}).get(g["game_id"]) in ("VERIFIED", "TIME_CHANGED") else None,
            "schedule_check": ((DQ[-1] if DQ else {}).get("schedule_check") or {}).get(g["game_id"]),
            "schedule_sources": (DQ[-1] if DQ else {}).get("schedule_sources")}


WRANK = {"INITIAL": 0, "6H": 1, "90M": 2, "30M": 3, "15M": 4}
MATERIAL = {"OUT", "DOUBTFUL", "QUESTIONABLE", "GAME_TIME_DECISION", "GTD", "NOT_WITH_TEAM", "SUSPENDED"}


def expected_window(tip, now):
    m = (tip - now).total_seconds() / 60
    return "30M" if m <= 30 else "90M" if m <= 90 else "6H" if m <= 360 else "INITIAL"


def validity(forecast, players, injuries, tip, now, started):
    """Is this frozen forecast still a fair basis for comparing with a CURRENT line? (the snapshot itself never changes)
    status: OUTDATED > REFRESH_PENDING > CONDITIONAL > STALE_STATS > CURRENT. Player-level invalidations listed separately."""
    reasons, player_invalid = [], {}
    win = forecast["window"]
    rv_at = (forecast.get("revalidated") or {}).get("at")
    # the model last evaluated this game at: the snapshot, or a later re-check that found no material change
    evaluated_at = max(_dt(forecast["created_at"]), _dt(rv_at)) if rv_at else _dt(forecast["created_at"])
    if not started:
        exp = expected_window(tip, now)
        opens = tip - timedelta(minutes={"6H": 360, "90M": 90, "30M": 30}.get(exp, 10 ** 6))
        if exp != "INITIAL" and evaluated_at < opens:
            # V56: the next scheduled re-check has not run yet. The projection stands until it does (any injury change is
            # caught below); it is shown with that notice and never backs an opportunity
            reasons.append(f"REFRESH_PENDING:{win}->{exp}")
    age_h = (now - evaluated_at).total_seconds() / 3600
    if age_h > 24:
        reasons.append(f"OUTDATED_AGE:{age_h:.0f}h")
    # injury news after the snapshot about a player it expected to play meaningful minutes
    proj = {}
    for pl in players.values():
        proj.setdefault(pl["player_id"], pl)
    for side in ("home", "away"):
        for i in injuries[side]:
            pl = proj.get(i["player_id"])
            # incorporated only when the model ran AFTER the news (new snapshot or a no-change re-check)
            if rv_at and i.get("observed_at") and _dt(i["observed_at"]) <= _dt(rv_at):
                continue
            if i.get("changed_after_snapshot", i["after_snapshot"]) and i["status"] in MATERIAL and pl \
                    and (pl["minutes"].get("mean") or 0) >= 12 and (pl["p_dnp"] or 0) < 0.5:
                reasons.append(f"INJURY_AFTER_SNAPSHOT:{pl['player']}:{i['status']}")
                player_invalid[i["player_id"]] = i["status"]
    rs = forecast.get("roster_check") or {}
    if rs.get("status") == "ROSTER_UNCERTAIN":
        reasons.append("ROSTER_UNCERTAIN:" + ",".join(sorted({x.get("player") or x["player_id"] for x in rs["conflicts"] + rs["unverified"]}))[:200])
        for x in rs["conflicts"] + rs["unverified"]:
            player_invalid[x["player_id"]] = "ROSTER_UNCERTAIN"
    pubs = forecast.get("publication") or {}
    if "CONDITIONAL" in (pubs.get("GAME"), pubs.get("PROPS")):
        reasons.append("CONDITIONAL")
    if (forecast.get("freshness") or {}).get("quality") == "STALE_STATS":
        reasons.append("STALE_STATS")
    status = ("ROSTER_UNCERTAIN" if any(r.startswith("ROSTER_UNCERTAIN") for r in reasons) else
              "OUTDATED" if any(r.startswith(("OUTDATED", "INJURY_AFTER")) for r in reasons) else
              "REFRESH_PENDING" if any(r.startswith("REFRESH_PENDING") for r in reasons) else
              "CONDITIONAL" if "CONDITIONAL" in reasons else "STALE_STATS" if "STALE_STATS" in reasons else "CURRENT")
    return {"status": status, "reasons": reasons, "evaluable": status == "CURRENT", "player_invalid": player_invalid,
            "checked_at": now.isoformat(timespec="seconds")}


REJECT = {"INCONSISTENT_OFFER": "oferta incoherente", "ONE_SIDED_PRICE": "falta el otro lado de la misma casa",
          "PLAYER_NOT_IN_GAME": "jugador fuera del partido", "UNMATCHED": "jugador/partido sin identificar"}
MOVE_LIMIT = {"PTS": 3, "REB": 2, "AST": 2, "3PM": 1.5, "PRA": 4, "PR": 4, "PA": 4, "RA": 3, "FGA": 3, "FGM": 2, "3PA": 2,
              "TOTAL": 6, "SPREAD": 3, "TEAM_TOTAL": 4}
ODDS_VAL = {"checked": 0, "displayed": 0, "rejected": defaultdict(int), "caution": defaultdict(int)}
REL_COUNT = defaultdict(lambda: defaultdict(int))
DIAG = {}                 # per-game diagnosis of prop states by root cause (published as data/diagnostics.json)
# MODEL axis: per-market prospective evidence from settled pregame quotes (aggregates only)
_pes = os.path.join(D, "odds", "pregame_eval_summary.json")
MODEL_EVIDENCE = {m: {k: v for k, v in e.items() if k != "calibration"} for m, e in
                  ((json.load(open(_pes)).get("model_evidence") or {}) if os.path.exists(_pes) else {}).items()}
# immutable pregame record of every displayed real quote with the model's probability and reliability state
# (licensed prices: lives under data/odds, encrypted in the public state branch)
PE = sqlite3.connect(os.path.join(D, "odds", "pregame_evals.db")) if os.path.isdir(os.path.join(D, "odds")) and not EXPORT_STACK else None
if PE is not None:
    PE.executescript("""CREATE TABLE IF NOT EXISTS evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT,
        team_side TEXT, player_id TEXT, side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT,
        snapshot_id TEXT, snapshot_created_at TEXT, p_model REAL, p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT,
        recorded_at TEXT, PRIMARY KEY (game_id, provider, book, market, team_side, player_id, side, line, captured_at, snapshot_id));
      CREATE TRIGGER IF NOT EXISTS trg_pe_upd BEFORE UPDATE ON evals BEGIN SELECT RAISE(ABORT,'evals are append-only'); END;
      CREATE TRIGGER IF NOT EXISTS trg_pe_del BEFORE DELETE ON evals BEGIN SELECT RAISE(ABORT,'evals are append-only'); END;""")


_RP = os.path.join(D, "live", "lineups_reported.json")
_REPORTED = (json.load(open(_RP)).get("games") or {}) if os.path.exists(_RP) else {}
_OST = os.path.join(D, "odds", "odds_status.json")
_COVER = ((json.load(open(_OST)).get("providers") or {}).get("the_odds_api") or {}).get("coverage") or {} if os.path.exists(_OST) else {}


def no_market_reason(g, tip_dt):
    c = (_COVER.get("games") or {}).get(g["game_id"])
    mins = (tip_dt - NOW).total_seconds() / 60
    if not _COVER:
        return {"code": "NO_COVERAGE_CHECK", "text": "sin comprobación reciente del proveedor de cuotas"}
    if _COVER.get("error"):
        return {"code": "PROVIDER_ERROR", "text": f"The Odds API no respondió ({_COVER['error']})"}
    if c is None:
        return {"code": "OUTSIDE_CHECK_WINDOW", "text": "partido fuera de la ventana de consulta (más de 24 h para el inicio)"}
    if c["status"] == "NOT_LISTED_BY_PROVIDER":
        return {"code": "NOT_LISTED_BY_PROVIDER", "text": "The Odds API todavía no publica este partido"}
    if c["status"] != "MATCHED":
        return {"code": c["status"], "text": "el evento del proveedor no coincide de forma única con este partido"}
    if mins > 150:
        return {"code": "BEFORE_PROPS_WINDOW", "text": "listado por The Odds API; las líneas se compran dentro de las 2.5 h previas al inicio (plan gratuito)"}
    return {"code": "LISTED_NOT_CAPTURED", "text": "listado por The Odds API, aún sin líneas capturadas (presupuesto diario o próxima consulta)"}


def validate_quotes(rows, store, gid):
    """Annotate each priced side: display flag + quote codes. A line from one book is never paired with another's price."""
    pairs = defaultdict(dict)
    for o in rows:
        pairs[(o["provider"], o["book"], o["market"], o.get("team_side") or "", o.get("player_id") or "", abs(o["line"] or 0))][o["side"]] = o
    for o in rows:
        ODDS_VAL["checked"] += 1
        bl = set(o.get("blockers") or [])
        rej = [b for b in bl if b in REJECT]
        codes = []
        if rej:
            o["display"] = False
            for b in rej:
                ODDS_VAL["rejected"][b] += 1
            continue
        o["display"] = True
        ODDS_VAL["displayed"] += 1
        if "STALE_ODDS" in bl:
            codes.append("D_STALE_QUOTE")
        k = (o["provider"], o["book"], o["market"], o.get("team_side") or "", o.get("player_id") or "", abs(o["line"] or 0))
        other = next((v for sd, v in pairs[k].items() if sd != o["side"]), None)
        if other and o.get("captured_at") and other.get("captured_at") and abs((_dt(o["captured_at"]) - _dt(other["captured_at"])).total_seconds()) > 1800:
            codes.append("D_MIXED_CAPTURE")
        lim = MOVE_LIMIT.get(o["market"])
        if lim and store is not None and o["line"] is not None:
            prev = store.q("""SELECT line, captured_at FROM odds_quotes WHERE provider=? AND book=? AND game_id=? AND market=? AND side=?
                              AND COALESCE(player_id,'')=? AND team_side=? AND captured_at < ? AND available=1 ORDER BY captured_at DESC LIMIT 1""",
                           (o["provider"], o["book"], gid, o["market"], o["side"], o.get("player_id") or "", o.get("team_side") or "", o["captured_at"]))
            if prev and prev[0]["line"] is not None and abs(prev[0]["line"] - o["line"]) > lim \
                    and (_dt(o["captured_at"]) - _dt(prev[0]["captured_at"])).total_seconds() < 3 * 3600:
                codes.append("D_ABNORMAL_MOVE")
        for c_ in codes:
            ODDS_VAL["caution"][c_] += 1
        o["quote_codes"] = codes


UNPUBLISHED_PROVIDERS = {"bovada"}   # terms forbid publication without written consent: stored history is never published
CLOSE_VERIFY_MIN = 30      # a pre-tip line is a verified CLOSING line only if a successful fetch returned the event this close to tip
MAIN_MIN_MINUTES = 12      # players below this projected minutes (or P(DNP) >= 0.5) go to the secondary props list
P_DNP, MIN_RAW = {}, {}
HAS_GDIST = bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='game_distributions'").fetchone())

_cp = os.path.join(D, "odds", "credits.json")
_CREDITS = json.load(open(_cp)) if os.path.exists(_cp) else None
from nba_platform.results.finals import final_scores as _final_scores
SCORES = _final_scores(D)
for g in games:
    snap = c.execute("""SELECT * FROM forecast_snapshots WHERE game_id=? AND created_at < ? ORDER BY created_at DESC LIMIT 1""",
                     (g["game_id"], g["tip_utc"])).fetchone()
    home, away = TEAM.get(g["home_team_id"]), TEAM.get(g["away_team_id"])
    if not home or not away:
        continue
    status = {1: "SCHEDULED", 2: "LIVE", 3: "FINAL"}.get(g["status"], "SCHEDULED")
    base = {"game_id": g["game_id"], "date_et": g["game_date_et"], "tip_utc": g["tip_utc"], "status": status,
            "home": home, "away": away,
            "final": {"home": g["home_score"], "away": g["away_score"]} if status == "FINAL" else None}
    # V47 NBA Cup: competition, phase, whether it counts for the regular season, neutral site (official schedule facts),
    # and days of rest of each team (schedule only; the model applies no knockout or rest adjustment beyond its own)
    cup_ = cup_classify(g["game_id"])
    if cup_:
        base["cup"] = cup_
    if status != "FINAL":
        rest_ = {}
        for s_, tid_ in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
            prev_ = c.execute("""SELECT MAX(game_date_et) FROM games WHERE (home_team_id=? OR away_team_id=?) AND game_date_et < ?""",
                              (tid_, tid_, g["game_date_et"])).fetchone()[0]
            rest_[s_] = (pd.Timestamp(g["game_date_et"]) - pd.Timestamp(prev_)).days - 1 if prev_ else None
        base["rest_days"] = rest_
    if status != "FINAL" and g["game_id"] in SCORES and not SCORES[g["game_id"]]["has_box"]:
        # final score known (team totals only): shown as such; player props stay pending until a box exists
        base["final_score"] = {k: SCORES[g["game_id"]][k] for k in ("home", "away", "source")}
    if snap is None:
        slate.append({**base, "forecast": None})
        continue
    if snap["created_at"] >= g["tip_utc"]:
        integrity["post_tip_snapshot"] += 1
        continue
    sid = snap["snapshot_id"]
    ctx = json.loads(snap["context"])
    pubs = {(p["component"], p["team_id"]): dict(p) for p in c.execute("SELECT * FROM forecast_publications WHERE snapshot_id=?", (sid,))}
    for p in pubs.values():
        p["scenarios"] = json.loads(p["scenarios"])
    payload = json.loads(c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()[0])
    gp = pubs.get(("GAME", 0))
    labels = [gp["published_label"]] if gp and gp["published_label"] else [k for k in payload if k != "MIX"]

    def mk(label):
        m = payload[label]["markets"]
        return {"proj_home": r(m["projected_home"], 1), "proj_away": r(m["projected_away"], 1),
                "p_home_win": r(m["p_home_win"], 4), "p_away_win": r(m["p_away_win"], 4),
                "fair_ml_home": r(m["fair_ml_home"], 0), "fair_ml_away": r(m["fair_ml_away"], 0),
                "fair_spread_home": r(m["model_fair_spread_home"], 1), "fair_total": r(m["model_fair_total"], 1),
                "p_ot": r(m["p_overtime"], 4),
                "margin": {k: r(v, 1) for k, v in m["margin"].items()}, "total": {k: r(v, 1) for k, v in m["total"].items()},
                "team_total_home": {k: r(v, 1) for k, v in m["team_total_home"].items()},
                "team_total_away": {k: r(v, 1) for k, v in m["team_total_away"].items()},
                "alt_spreads_home": [{"line": a["spread"], "p": r(a["p_cover"], 4)} for a in m["alt_spreads_home"]],
                "alt_totals": [{"line": a["total"], "p_over": r(a["p_over"], 4)} for a in m["alt_totals"]]}

    scen_info = {s["label"]: s for s in (gp["scenarios"] if gp else [])}
    game_markets = [{"label": lb, "conditions": cond_text(scen_info.get(lb, {}).get("conditions", {})),
                     "weight": scen_info.get(lb, {}).get("weight"), "markets": mk(lb)} for lb in labels]
    # injuries: official observations attached to this game, latest per player, with source and timestamps
    inj = defaultdict(list)
    at_snap = {}                       # status each player had in the report the snapshot could see
    for o in c.execute("""SELECT * FROM injury_status WHERE game_id=? ORDER BY observed_at""", (g["game_id"],)):
        inj[o["player_id"]] = dict(o)
        if o["observed_at"] <= snap["created_at"]:
            at_snap[o["player_id"]] = o["status"]
    injuries = {"home": [], "away": []}
    for pid, o in inj.items():
        side = "home" if o["team_id"] == g["home_team_id"] else "away"
        injuries[side].append({"player_id": pid, "player": pname(pid), "status": o["status"], "reason": o["reason"],
                               "source": o["source"], "report_ts": o["report_ts"], "observed_at": o["observed_at"],
                               "after_snapshot": o["observed_at"] > snap["created_at"],
                               "status_at_snapshot": at_snap.get(pid),
                               # a re-published report repeating the same status is not news
                               "changed_after_snapshot": o["observed_at"] > snap["created_at"] and at_snap.get(pid) != o["status"]})
    # V56: what the snapshot itself changed with official evidence (last official absence, trade / waiver)
    adj_ = ctx.get("availability_adjustments") or []
    for a_ in adj_:
        if a_["rule"] == "LAST_OFFICIAL_ABSENCE" and a_["player_id"] not in inj:
            injuries["home" if a_["team_id"] == g["home_team_id"] else "away"].append(
                {"player_id": a_["player_id"], "player": pname(a_["player_id"]), "status": "OUT", "reason": a_["reason"], "carried": True,
                 "source": "last_official_absence", "report_ts": a_["report_ts"], "observed_at": a_["observed_at"], "after_snapshot": False,
                 "status_at_snapshot": "OUT", "changed_after_snapshot": False, "from_game": a_["from_game"]})
        elif a_["rule"] == "TEAM_CHANGE" and a_.get("to_team"):
            BOOK.add(a_["player_id"], a_["to_team"], snap["created_at"], "TRANSACTION")
    # props: published label(s) for the PROPS component
    pp = pubs.get(("PROPS", 0))
    plabels = [pp["published_label"]] if pp and pp["published_label"] else sorted({x[0] for x in c.execute(
        "SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,))})
    pscen = {s["label"]: s for s in (pp["scenarios"] if pp else [])}
    rows = c.execute(f"""SELECT * FROM prop_forecasts WHERE snapshot_id=? AND scenario IN ({','.join('?' * len(plabels))})
                         AND market IN ({','.join('?' * len(MARKETS))})""", (sid, *plabels, *MARKETS)).fetchall()
    players = {}
    for p in rows:
        key = (p["scenario"], p["player_id"])
        if key not in players:
            tid = p["team_id"]
            opp = g["away_team_id"] if tid == g["home_team_id"] else g["home_team_id"]
            if last_team.get(p["player_id"]) not in (None, tid):
                integrity["team_mismatch"].append([p["player_id"], tid, last_team.get(p["player_id"])])
            players[key] = {"player_id": p["player_id"], "player": pname(p["player_id"]),
                            "pos": (names.get(p["player_id"]) or {}).get("position"), "team": TEAM[tid]["tri"],
                            "opp": TEAM[opp]["tri"], "home": tid == g["home_team_id"], "scenario": p["scenario"],
                            "minutes": {"mean": r(p["minutes_mean"], 1)}, "p_dnp": r(p["p_dnp"], 3), "markets": {}}
        P_DNP[(sid, *key)], MIN_RAW[(sid, *key)] = p["p_dnp"] or 0.0, p["minutes_mean"] or 0.0
        q_raw = p["p_over_fair"]
        q_cal = float(apply_production(p["market"], [q_raw], CAL)[0]) if q_raw is not None and p["market"] in CAL["markets"] else None
        players[key]["markets"][p["market"]] = {
            "mean": r(p["mean"]), "median": r(p["median"], 1), "p10": r(p["p10"], 1), "p25": r(p["p25"], 1),
            "p75": r(p["p75"], 1), "p90": r(p["p90"], 1), "sd": r(p["sd"]), "fair_line": r(p["model_fair_line"], 1),
            "p_over_raw": r(q_raw, 4), "p_over": r(q_cal, 4), "p_under": r(1 - q_cal, 4) if q_cal is not None else None,
            "fair_odds_over": american(q_cal), "fair_odds_under": american(1 - q_cal) if q_cal is not None else None}
    # full Monte Carlo distributions (V6 snapshots onward); older snapshots have none -> calculator disabled
    for dr in c.execute(f"""SELECT * FROM prop_distributions WHERE snapshot_id=? AND scenario IN ({','.join('?' * len(plabels))})""",
                        (sid, *plabels)):
        key = (dr["scenario"], dr["player_id"])
        if key in players:
            players[key].setdefault("dist", {})[dr["market"]] = {"n": dr["n"], "lo": dr["lo"], "c": json.loads(dr["counts"])}
    # V56 (main model and its fallbacks only): what a prop line is about is his box line GIVEN that he plays (books void it
    # otherwise). Exact, parameter-free; P(no juega) stays next to it; `mean_all` keeps the snapshot's own mean.
    if EXPORT_STACK:
        for pl in players.values():
            for mk_, dd in (pl.get("dist") or {}).items():
                m_ = pl["markets"].get(mk_)
                if m_ is None:
                    continue
                m_["mean_all"] = m_["mean"]
                cc = given_played(dd["lo"], dd["c"], P_DNP.get((sid, pl["scenario"], pl["player_id"])))
                if cc == dd["c"]:
                    continue
                s_ = cond_summary(dd["lo"], cc)
                q_ = float(apply_production(mk_, [s_["p_over"]], CAL)[0]) if mk_ in CAL["markets"] else None
                m_.update({"mean": r(s_["mean"]), "median": r(s_["median"], 1), "sd": r(s_["sd"]), "fair_line": r(s_["fair_line"], 1),
                           **{k: r(s_[k], 1) for k in ("p10", "p25", "p75", "p90")}, "p_over_raw": r(s_["p_over"], 4), "p_over": r(q_, 4),
                           "p_under": r(1 - q_, 4) if q_ is not None else None, "fair_odds_over": american(q_),
                           "fair_odds_under": american(1 - q_) if q_ is not None else None})
                pl["dist"][mk_] = {"n": sum(cc), "lo": dd["lo"], "c": cc}
                pl["given_played"] = True
            pd_ = P_DNP.get((sid, pl["scenario"], pl["player_id"])) or 0
            if pl.get("given_played") and pl["minutes"].get("mean") is not None and pd_ < 1:
                pl["minutes"]["if_plays"] = r(MIN_RAW[(sid, pl["scenario"], pl["player_id"])] / (1 - pd_), 1)
    # minutes distribution of the published minutes label per team
    mins = {}
    for side in ("home", "away"):
        tid = g[f"{side}_team_id"]
        mp = pubs.get(("MINUTES", tid))
        mlabels = [mp["published_label"]] if mp and mp["published_label"] else [s["label"] for s in (mp or {}).get("scenarios", [])]
        for m in c.execute(f"""SELECT * FROM minutes_forecasts WHERE snapshot_id=? AND team_id=? AND scenario IN
                               ({','.join('?' * len(mlabels))})""", (sid, tid, *mlabels)):
            mins[(m["scenario"], m["player_id"])] = {"mean": r(m["mean"], 1), "p10": r(m["p10"], 1), "p90": r(m["p90"], 1),
                                                     "median": r(m["median"], 1)}
    for (lb, pid), pl in players.items():
        # props label -> team minutes label: MIX<->MIXTURE, H{i}A{j}<->S{i}/S{j}, BASE<->BASE
        cand = [v for (ml, mpid), v in mins.items() if mpid == pid]
        if len(cand) == 1:
            pl["minutes"].update(cand[0])
    late = {i["player_id"]: i for side in ("home", "away") for i in injuries[side]
            if i["after_snapshot"] and i["status"] in ("OUT", "DOUBTFUL", "NOT_WITH_TEAM", "SUSPENDED")}
    conflict_ids = set()
    for pl in players.values():
        if pl["player_id"] in late and (pl["minutes"].get("mean") or 0) > 0:
            pl["late_status"] = {k: late[pl["player_id"]][k] for k in ("status", "reason", "report_ts")}
            conflict_ids.add(pl["player_id"])
    # only players the frozen snapshot still projected to play are real conflicts; a later report that
    # repeats an absence the snapshot already used is not
    late = {k: v for k, v in late.items() if k in conflict_ids}
    starters = {}
    # V23: CONFIRMED only from a verifiable official source used by this snapshot; REPORTED (provider, unverified) and
    # PROJECTED (model) are kept apart and never promoted. Changes vs the previous snapshot's projection are listed.
    _prev = c.execute("SELECT context, created_at, refresh_window FROM forecast_snapshots WHERE game_id=? AND created_at < ? "
                      "ORDER BY created_at DESC LIMIT 1", (g["game_id"], snap["created_at"])).fetchone()
    _pctx = json.loads(_prev[0]) if _prev else None
    _rep = (_REPORTED.get(g["game_id"]) or {})
    for side in ("home", "away"):
        sc = ctx["scenarios"][side][0]
        tid_ = g["home_team_id"] if side == "home" else g["away_team_id"]
        conf = (ctx.get("confirmed_starters") or {}).get(side)
        lu_ = c.execute("SELECT source, observed_at FROM lineup_snapshots WHERE game_id=? AND team_id=? AND state='CONFIRMED' "
                        "AND observed_at <= ? ORDER BY observed_at DESC LIMIT 1", (g["game_id"], tid_, snap["created_at"])).fetchone() if conf else None
        prev_five = set(((_pctx or {}).get("scenarios") or {}).get(side, [{}])[0].get("starters") or []) if _pctx else set()
        cur_five = list(sc["starters"])
        r_ = _rep.get(side)
        rep_five = set(r_["starters"]) if r_ and r_.get("complete") else set()
        # V41 classes (pregame information only): CONFIRMADO official five; INCIERTO when the player's own status is
        # doubtful, the five changes across scenarios, the recent-starts rule or the provider report disagrees;
        # PROBABLE otherwise. Bench players that any of those sources puts in the five are flagged INCIERTO too.
        avail_ = list((ctx.get("available") or {}).get(side) or [])
        pm_ = {pl["player_id"]: (pl["minutes"].get("mean") or 0) for pl in players.values() if pl["scenario"] == plabels[0]}
        alt5 = recent_start_five(avail_, g["game_date_et"], pm_) if avail_ else set()
        unc_ = set((ctx.get(side) or {}).get("uncertain") or [])
        all_sc = [set(x.get("starters") or []) for x in ctx["scenarios"][side]]
        def _cls(pid, in_five):
            if conf:
                return ("CONFIRMADO" if pid in conf else "SUPLENTE_CONFIRMADO"), []
            why = []
            if pid in unc_:
                why.append("estado en duda")
            if in_five and len(all_sc) > 1 and not all(pid in x for x in all_sc):
                why.append("depende del escenario de lesiones")
            if alt5 and (pid in alt5) != in_five:
                why.append("sus titularidades recientes " + ("no lo ponen de titular" if in_five else "lo ponen de titular"))
            if rep_five and (pid in rep_five) != in_five:
                why.append("Highlightly reporta " + ("otro titular" if in_five else "que es titular"))
            return ("INCIERTO" if why else ("PROBABLE" if in_five else "SUPLENTE_PROBABLE")), why
        cls_five = {s_: _cls(s_, True) for s_ in cur_five}
        bench_watch = [{"player_id": x, "player": pname(x), "class": _cls(x, False)[0], "why": _cls(x, False)[1]}
                       for x in sorted(set(avail_) - set(cur_five), key=lambda x: -pm_.get(x, 0)) if _cls(x, False)[0] == "INCIERTO"]
        starters[side] = {"state": "CONFIRMED" if conf else ctx[side]["lineup_state"],
                          "bench_watch": bench_watch,
                          "source": ("NBA oficial (boxscore pregame)" if (lu_ and lu_[0] == "nba_cdn_pregame_box") else lu_[0]) if lu_ else None,
                          "confirmed_at": lu_[1] if lu_ else None, "snapshot_at": snap["created_at"],
                          "players": [{"player_id": s, "player": pname(s), "status": "CONFIRMED_STARTER" if conf and s in conf else "PROJECTED_STARTER",
                                       "class": cls_five[s][0], "why": cls_five[s][1],
                                       "reported": (s in rep_five) if rep_five else None} for s in cur_five],
                          "changes_vs_previous": ({"in": [pname(x) for x in cur_five if x not in prev_five],
                                                   "out": [pname(x) for x in prev_five if x not in cur_five], "previous_window": _prev[2]}
                                                  if prev_five and prev_five != set(cur_five) else None),
                          "reported": ({"source": r_["source"], "observed_at": r_["observed_at"], "state": "REPORTED (no oficial)",
                                        "players": [pname(x) for x in r_["starters"]],
                                        "differs_from_projection": sorted(pname(x) for x in rep_five - set(cur_five)),
                                        "projected_not_reported": sorted(pname(x) for x in set(cur_five) - rep_five)}
                                       if rep_five and _dt(g["tip_utc"]) > NOW else None)}
    by_team = defaultdict(list)
    for pl in players.values():
        if pl["scenario"] == plabels[0]:
            by_team["home" if pl["home"] else "away"].append(pl)
    key_players = {s: [{"player_id": x["player_id"], "player": x["player"], "min": x["minutes"].get("mean"),
                        "pts": x["markets"].get("PTS", {}).get("mean"), "reb": x["markets"].get("REB", {}).get("mean"),
                        "ast": x["markets"].get("AST", {}).get("mean")}
                       for x in sorted(v, key=lambda z: -(z["minutes"].get("mean") or 0))[:3]] for s, v in by_team.items()}
    # V9: injury-impact-ranking-v1 (presentation triage only; the model already used every absence)
    important = {}
    lab0 = plabels[0] if plabels else None
    for side in ("home", "away"):
        tid = g[f"{side}_team_id"]
        proj = {pl["player_id"]: {"min": pl["minutes"].get("mean"), "pts": (pl["markets"].get("PTS") or {}).get("mean")}
                for pl in players.values() if pl["scenario"] == lab0 and pl["home"] == (side == "home")}
        absn = [i for i in injuries[side] if i["status"] != "AVAILABLE"]
        ranked = inj_impact.rank_absences(season, tid, g["game_date_et"], absn,
                                          {k: (v or {}).get("position") for k, v in names.items()}, proj, {})
        for o in ranked:
            for b in o["beneficiaries"]:
                b["player"] = pname(b["player_id"])
            # computed effect only where the model actually simulated both cases (conditional scenarios)
            eff = {"PLAYS": [], "OUT": []}
            for gm_ in game_markets:
                for cnd in gm_["conditions"]:
                    if cnd["player_id"] == o["player_id"]:
                        pw = gm_["markets"]["p_home_win"] if side == "home" else gm_["markets"]["p_away_win"]
                        eff["OUT" if cnd["state"] == "OUT" else "PLAYS"].append(pw)
            o["scenario_effect"] = ({"team_win_if_plays": r(np.mean(eff["PLAYS"]), 4), "team_win_if_out": r(np.mean(eff["OUT"]), 4)}
                                    if eff["PLAYS"] and eff["OUT"] else None)
            o.pop("score", None)
        important[side] = ranked
    # refresh windows that were evaluated but produced no new snapshot (inputs unchanged): the frozen
    # forecast was re-validated at that time, so the page can say so instead of looking stale
    checks = [{"window": jr["job_id"].split(":")[1], "at": jr["finished_at"], "status": jr["status"]}
              for jr in c.execute("SELECT job_id, finished_at, status FROM job_runs WHERE job_id LIKE ? ORDER BY finished_at",
                                  (g["game_id"] + ":%",))]
    forecast_checked = [x for x in checks if x["status"] == "SKIPPED" and x["at"] and x["at"] > snap["created_at"]]
    _hz = json.loads(snap["hashes"]) if snap["hashes"] else {}
    forecast = {"snapshot_id": sid, "stack": EXPORT_STACK or "STACK_V2_ENV",
                "input_layers": {k: _hz.get(k) for k in ("ROSTER", "INJURY", "STARTERS")},
                # V44 same-information check across models: what the snapshot KNEW (official statuses, available players,
                # confirmed fives for this game), independent of each model's fitted play rates and of which 15-minute
                # report file carried those same statuses
                "info_fp": __import__("nba_platform.core.hashing", fromlist=["sha"]).sha(
                    # V56: compared on the inputs BEFORE the main model's own evidence rules (info_basis), so using more
                    # official evidence than the Champion never sends the page to a fallback that ignores it
                    {"st": (ctx.get("info_basis") or {}).get("statuses", ctx.get("statuses")),
                     "av": (ctx.get("info_basis") or {}).get("available", ctx.get("available")), "cs": ctx.get("confirmed_starters")}),
                "availability_adjustments": [{**a_, "player": pname(a_["player_id"]), "from": TEAM.get(a_.get("from_team"), {}).get("tri"),
                                              "to": TEAM.get(a_.get("to_team"), {}).get("tri")} for a_ in adj_],
                "revalidated": forecast_checked[-1] if forecast_checked else None, "window": snap["refresh_window"], "created_at": snap["created_at"], "flag": snap["flag"],
                "model": snap["model_name"], "model_version": snap["model_version"], "stack": ctx.get("stack"),
                "calibration": ctx.get("calibration"), "input_hash": snap["input_hash"][:12],
                "minutes_before_tip": r(ctx.get("minutes_before_tip"), 0), "data_flags": ctx.get("data_flags", []),
                "injury_report": {k: (ctx.get("sources") or {}).get(k) for k in ("injury_report_url", "captured_at")},
                "publication": {"GAME": gp["publication"] if gp else None, "PROPS": pp["publication"] if pp else None,
                                "weights_source": (gp or {}).get("weights_source")},
                "game_markets": game_markets, "starters": starters, "injuries": injuries, "important_absences": important,
                "impact_model": inj_impact.VERSION, "key_players": key_players,
                "has_distributions": any("dist" in p for p in players.values()),
                "late_status_conflicts": [{"player": pname(p), **{k: v[k] for k in ("status", "report_ts")}} for p, v in late.items()]}
    for pl in players.values():
        player_refs[pl["player_id"]].append({"game_id": g["game_id"], "date_et": g["game_date_et"], "opp": pl["opp"],
                                             "home": pl["home"], "scenario": pl["scenario"], "minutes": pl["minutes"],
                                             "markets": {k: {x: v[x] for x in ("mean", "median", "p10", "p90")} for k, v in pl["markets"].items()}})
    # V8: exact game-level Monte Carlo distributions of the published label(s) (same simulations as props)
    gdist = defaultdict(dict)
    for dr in ([] if not HAS_GDIST else c.execute(f"""SELECT * FROM game_distributions WHERE snapshot_id=? AND scenario IN ({','.join('?' * len(labels))})""",
                        (sid, *labels))):
        gdist[dr["scenario"]][dr["market"]] = {"n": dr["n"], "lo": dr["lo"], "c": json.loads(dr["counts"])}
    for gm_ in game_markets:
        if gm_["label"] in gdist:
            gm_["dist"] = gdist[gm_["label"]]
    forecast["has_game_distributions"] = bool(gdist)
    # coherence: player points (same simulations) must add up to the team totals
    coh = {}
    for gm_ in game_markets:
        for side, key in (("home", "proj_home"), ("away", "proj_away")):
            sp = sum((lambda m_: m_.get("mean_all", m_.get("mean")))(pl["markets"].get("PTS") or {}) or 0 for pl in players.values()
                     if pl["scenario"] == gm_["label"] and pl["home"] == (side == "home"))
            if any(pl["scenario"] == gm_["label"] for pl in players.values()):
                coh.setdefault(gm_["label"], {})[side] = {"team": gm_["markets"][key], "sum_players": r(sp, 1)}
                integrity["coherence_max_gap"] = max(integrity["coherence_max_gap"], abs((gm_["markets"][key] or 0) - sp))
    forecast["coherence"] = coh
    # sportsbook lines vs model (only real captured quotes; nothing when no provider is configured)
    # rotation relevance for the Player Props tab (main list vs secondary list)
    for pl in players.values():
        pl["rotation"] = "MAIN" if (pl["minutes"].get("mean") or 0) >= MAIN_MIN_MINUTES and (pl["p_dnp"] or 0) < 0.5 else "SECONDARY"
    proj_ = [{"player_id": pl["player_id"], "player": pl["player"], "team_id": TEAM_ID_BY_TRI[pl["team"]],
              "minutes": pl["minutes"].get("mean")} for pl in players.values() if pl["scenario"] == plabels[0]]
    forecast["roster_check"] = roster_check(BOOK, proj_, g["home_team_id"], g["away_team_id"])
    odds_rows = []
    tip_dt = _dt(g["tip_utc"])
    started = NOW >= tip_dt or status != "SCHEDULED"
    line_info = {}
    if odds_store is not None:
        # pregame integrity: once the game starts, only quotes captured strictly BEFORE tip are ever used
        qs = odds_store.current(game_id=g["game_id"], before=g["tip_utc"] if started else None)
        qs = [q for q in qs if q["provider"] not in UNPUBLISHED_PROVIDERS]
        if started:
            for prov in {q["provider"] for q in qs}:
                eids = {q["provider_event_id"] for q in qs if q["provider"] == prov}
                lf = max((odds_store.last_ok_fetch_before(prov, g["tip_utc"], e) or {}).get("requested_at") or "" for e in eids)
                gap = (tip_dt - _dt(lf)).total_seconds() / 60 if lf else None
                line_info[prov] = {"line_type": "CLOSING_VERIFIED" if gap is not None and gap <= CLOSE_VERIFY_MIN else "PREGAME_LAST",
                                   "last_fetch_before_tip": lf or None, "minutes_before_tip": None if gap is None else round(gap)}
        else:
            for prov in {q["provider"] for q in qs}:
                line_info[prov] = {"line_type": "CURRENT"}
        if qs:
            single = len(labels) == 1
            lb0 = labels[0]
            gd = {k: (v["lo"], v["c"]) for k, v in gdist.get(lb0, {}).items()} if single else None
            pdists = {pl["player_id"]: {m: (v["lo"], v["c"]) for m, v in (pl.get("dist") or {}).items()}
                      for pl in players.values() if pl["scenario"] == (plabels[0] if len(plabels) == 1 else None)}
            pregame = status == "SCHEDULED" and NOW < datetime.fromisoformat(g["tip_utc"].replace("Z", "+00:00"))
            odds_rows = odds_eval.build(qs, gd, pdists, CAL_PARAMS, GATE, NOW, pregame,
                                        set(late) | {i["player_id"] for s_ in ("home", "away") for i in injuries[s_]
                                                     if i["after_snapshot"] and i["status"] != "AVAILABLE"}, not single or len(plabels) != 1,
                                        {pid: pname(pid) for pid in {q.get("player_id") for q in qs} if pid},
                                        game_players={pl["player_id"] for pl in players.values()})
            own = {i["player_id"]: i["status"] for s_ in ("home", "away") for i in injuries[s_]}
            pl0 = {pl["player_id"]: pl for pl in players.values() if pl["scenario"] == plabels[0]}
            f_age = (min(NOW, tip_dt) - _dt(snap["created_at"])).total_seconds() / 60
            fr0 = freshness(g, snap, (forecast.get("injury_report") or {}).get("captured_at"), None)
            val0 = validity({**forecast, "freshness": fr0}, players, injuries, tip_dt, NOW, started)
            for o in odds_rows:
                o["line_type"] = (line_info.get(o["provider"]) or {}).get("line_type")
                # V32: ACTUAL only when re-verified recently; otherwise the last real line, labelled as earlier
                chk = odds_store.last_checked(o["provider"], o.get("provider_event_id"), o["market"], g["tip_utc"] if started else None)
                o["verified_at"] = max(x for x in (chk, o.get("captured_at")) if x) if (chk or o.get("captured_at")) else None
                o["line_type"] = odds_eval.line_state(o["line_type"], o["verified_at"], NOW)
                if o["line_type"] == "PREVIOUS":
                    if o.get("ev") is not None:
                        o["blockers"] = list(o.get("blockers") or []) + ["LINE_NOT_CURRENT"]
                        o["decision"], o["research"] = "NO_BET", False
                # only a CURRENT forecast may back an opportunity (research or value)
                why = [r.split(":")[0] for r in val0["reasons"]]
                if o.get("player_id") in val0["player_invalid"]:
                    why.append("PLAYER_STATUS_CHANGED")
                if why and o.get("ev") is not None:
                    o["blockers"] = list(o.get("blockers") or []) + [f"FORECAST_NOT_CURRENT:{w}" for w in sorted(set(why))]
                    o["decision"], o["research"] = "NO_BET", False
                pp_ = pl0.get(o.get("player_id")) or {}
                if o.get("ev") is not None:
                    odds_rank.block_stale(o, f_age)
                odds_rank.annotate(o, forecast_age_min=f_age, minutes=pp_.get("minutes"), p_dnp=pp_.get("p_dnp"),
                                   own_status=own.get(o.get("player_id")))
                if o.get("ev") is not None:
                    opportunities.append({"game_id": g["game_id"], "game": f"{away['tri']} @ {home['tri']}",
                                          "tip_utc": g["tip_utc"], "projection": ((pp_.get("markets") or {}).get(o["market"]) or {}).get("mean"), **o})
    validate_quotes(odds_rows, odds_store, g["game_id"])
    shown = [o for o in odds_rows if o.get("display", True)]
    forecast["odds"] = {"status": "OK" if shown else "NO_MARKET_DATA", "rows": shown,
                        "rejected": [{"book": o["book"], "market": o["market"], "player": o.get("player"), "side": o["side"],
                                      "reasons": [REJECT[b] for b in (o.get("blockers") or []) if b in REJECT]} for o in odds_rows if not o.get("display", True)][:50],
                        "books": sorted({o["book"] for o in shown}), "providers": line_info,
                        "last_capture": max((o["captured_at"] for o in shown if o.get("captured_at")), default=None)}
    if not shown:                                     # V22: exact cause per game, from the free /events coverage check
        forecast["odds"]["reason"] = no_market_reason(g, tip_dt)
    forecast["freshness"] = freshness(g, snap, (forecast.get("injury_report") or {}).get("captured_at"), forecast["odds"]["last_capture"])
    forecast["validity"] = validity(forecast, players, injuries, tip_dt, NOW, started)
    if forecast["validity"]["status"] == "CONDITIONAL" or "CONDITIONAL" in forecast["validity"]["reasons"]:
        forecast["validity"]["conditional_impact"] = scenario_impact(pscen, plabels, players, pname)
    # frozen snapshot data flags, judged with what is known NOW (coverage that arrived later, league deadlines)
    cov_now, due_ = {}, {}
    for side in ("home", "away"):
        t_ = g[f"{side}_team_id"]
        r_ = c.execute("""SELECT submitted FROM injury_report_coverage WHERE game_id=? AND team_id=? AND observed_at<=?
                          ORDER BY observed_at DESC LIMIT 1""", (g["game_id"], t_, NOW.isoformat())).fetchone()
        cov_now[t_] = {"submitted": r_[0]} if r_ else None
        prev_d = (_dt(g["tip_utc"]).astimezone(REL.ET).date() - timedelta(days=1)).isoformat()
        b2b = c.execute("SELECT 1 FROM games WHERE game_date_et=? AND (home_team_id=? OR away_team_id=?)", (prev_d, t_, t_)).fetchone() is not None
        due_[t_] = REL.injury_report_due(tip_dt, b2b)
    team_of = {pl["player_id"]: TEAM_ID_BY_TRI[pl["team"]] for pl in players.values()}
    fcl = REL.classify_flags(ctx.get("data_flags", []), cov_now, due_, NOW, team_of)
    gcodes = REL.game_codes(forecast["validity"], forecast.get("freshness"), fcl["game"], True, NOW, roster_verified_at(g["home_team_id"], g["away_team_id"]))
    own_all = {i["player_id"]: i["status"] for s_ in ("home", "away") for i in injuries[s_]}
    lineup_ok = {s_: (forecast.get("starters") or {}).get(s_, {}).get("state") == "CONFIRMED" for s_ in ("home", "away")}
    # the line a card shows: per player and market, the most balanced two-sided pair of one book
    sel = {}
    for o in forecast["odds"]["rows"]:
        if o["kind"] != "PLAYER":
            continue
        sel.setdefault((o["player_id"], o["market"], o["book"], o["line"]), {})[o["side"]] = o
    best = {}
    for (pid_, mk_, bk_, ln_), sd in sel.items():
        if "over" in sd and "under" in sd:
            qc_ = sorted(set((sd["over"].get("quote_codes") or []) + (sd["under"].get("quote_codes") or [])))
            # a verified recent pair beats an old one; then the most balanced pair
            rank_ = (bool(set(qc_) & REL.MARKET_STALE_CODES), abs((sd["over"].get("implied") or .5) - (sd["under"].get("implied") or .5)))
            if (pid_, mk_) not in best or rank_ < best[(pid_, mk_)][0]:
                best[(pid_, mk_)] = (rank_, qc_, bk_, ln_)
    for pl in players.values():
        pl["reliability"] = {}
        side_ = "home" if pl["home"] else "away"
        for mk_ in pl["markets"]:
            q_ = best.get((pl["player_id"], mk_))
            codes = REL.prop_codes(gcodes, pl, mk_, forecast["validity"]["player_invalid"].get(pl["player_id"]), {"codes": q_[1]} if q_ else None,
                                   own_status=own_all.get(pl["player_id"]), team_codes=(fcl["team"].get(team_of.get(pl["player_id"])) or []) + (["B_TRADE_UNCONFIRMED"] if pl["player_id"] in PENDING_TRADES else []))
            st_ = REL.state_of(codes)
            ms_ = REL.market_state({"codes": q_[1]} if q_ else None)
            unc_ = REL.prop_uncertainty(pl, own_all.get(pl["player_id"]), lineup_ok[side_], fcl["uncertainty"])
            pl["reliability"][mk_] = {"state": st_, "codes": [x for x in codes if not x.startswith("D_")],
                                      "market": ms_, "market_codes": [x for x in codes if x.startswith("D_")],
                                      "market_book": q_[2] if q_ else None, "market_line": q_[3] if q_ else None,
                                      "uncertainty": unc_}
            if not started and pl["scenario"] == plabels[0]:
                gd_ = DIAG.setdefault(g["game_id"], {"game": f"{away['tri']} @ {home['tri']}", "tip_utc": g["tip_utc"],
                                                     "props": defaultdict(int), "market": defaultdict(int), "root_causes": defaultdict(int)})
                gd_["props"][st_] += 1
                gd_["market"][ms_] += 1
                for x in set(REL.ROOT_CAUSE.get(x) for x in codes + unc_ if REL.ROOT_CAUSE.get(x)):
                    gd_["root_causes"][x] += 1
                    REL_COUNT["root_causes"][x] += 1
                REL_COUNT["props"][st_] += 1
                REL_COUNT["props_market"][ms_] += 1
                REL_COUNT["props_both"][f"{st_}+{ms_}"] += 1
                for x in codes:
                    if not x.startswith("D_"):
                        REL_COUNT["prop_codes"][x] += 1
                for x in unc_:
                    REL_COUNT["prop_uncertainty"][x] += 1
    if PE is not None and not started:
        opp_ = {"over": "under", "under": "over", "home": "away", "away": "home"}
        rows_ = forecast["odds"]["rows"]
        for o in rows_:
            if o.get("p_model") is None or o.get("captured_at") is None or o["captured_at"] >= g["tip_utc"]:
                continue
            oth = next((x for x in rows_ if x["provider"] == o["provider"] and x["book"] == o["book"] and x["market"] == o["market"]
                        and (x.get("team_side") or "") == (o.get("team_side") or "") and (x.get("player_id") or "") == (o.get("player_id") or "")
                        and x["side"] == opp_.get(o["side"]) and (x["line"] == o["line"] or (o["market"] == "SPREAD" and x["line"] == -(o["line"] or 0)))), None)
            rel_ = (players.get((plabels[0], o.get("player_id"))) or {}).get("reliability", {}).get(o["market"]) if o["kind"] == "PLAYER" else None
            st_ = rel_["state"] if rel_ else REL.state_of(gcodes + (o.get("quote_codes") or []))
            PE.execute("INSERT OR IGNORE INTO evals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (g["game_id"], g["tip_utc"], o["provider"], o["book"], o["kind"], o["market"], o.get("team_side") or "",
                        o.get("player_id") or "", o["side"], o["line"], o["price"], oth["price"] if oth else None, o["captured_at"],
                        sid, snap["created_at"], o["p_model"], o.get("p_push") or 0.0, oth.get("p_model") if oth else None,
                        st_, json.dumps((rel_["codes"] + rel_.get("market_codes", [])) if rel_ else gcodes + (o.get("quote_codes") or [])), NOW.isoformat()))
        PE.commit()
    gq = sorted({c_ for o in forecast["odds"]["rows"] if o["kind"] == "GAME" for c_ in (o.get("quote_codes") or [])})
    gdata = sorted(set(gcodes + fcl.get("game_markets", [])))
    gms = REL.market_state({"codes": gq} if any(o["kind"] == "GAME" for o in forecast["odds"]["rows"]) else None)
    gunc = sorted(set(fcl["uncertainty"] + [f"U_LINEUP_EXPECTED" for s_ in ("home", "away") if not lineup_ok[s_]][:1]))
    forecast["reliability"] = {"state": REL.state_of(gdata), "codes": gdata, "explain": REL.explain(gdata),
                               "market": gms, "market_codes": gq, "uncertainty": gunc, "uncertainty_explain": REL.explain(gunc),
                               "injury_report_due": {TEAM[t_]["tri"]: d_.isoformat() for t_, d_ in due_.items()}}
    if not started:
        REL_COUNT["game_markets"][forecast["reliability"]["state"]] += 1
        REL_COUNT["game_markets_market"][gms] += 1
    # V56: how much each projection moved since the first and the previous snapshot of this game, and what changed in between
    forecast["changes"] = projection_changes(c, g, snap, plabels, pname) if EXPORT_STACK else None
    detail = {**base, "forecast": forecast, "experimental": experimental_compare(g, snap) if snap else [],
              "props": {"labels": [{"label": lb, "conditions": cond_text(pscen.get(lb, {}).get("conditions", {})),
                                    "weight": pscen.get(lb, {}).get("weight")} for lb in plabels],
                        "players": sorted(players.values(), key=lambda x: (x["scenario"], not x["home"], -(x["minutes"].get("mean") or 0)))}}
    json.dump(detail, open(os.path.join(OUT, "games", f"{g['game_id']}.json"), "w"), separators=(",", ":"))
    lite = {k: forecast[k] for k in ("snapshot_id", "stack", "input_layers", "info_fp", "window", "created_at", "flag", "publication", "starters", "key_players",
                                     "minutes_before_tip", "has_distributions", "late_status_conflicts")}
    lite["injury_count"] = {s: len(v) for s, v in injuries.items()}
    lite["has_game_distributions"] = forecast["has_game_distributions"]
    lite["odds_status"] = forecast["odds"]["status"]
    lite["odds_books"] = forecast["odds"]["books"]
    lite["injuries"] = {s: [i for i in v if i["status"] not in ("AVAILABLE",)] for s, v in injuries.items()}
    lite["revalidated"] = forecast.get("revalidated")
    lite["freshness"] = forecast["freshness"]
    lite["validity"] = forecast["validity"]
    lite["roster_check"] = forecast["roster_check"]
    lite["reliability"] = forecast["reliability"]
    lite["important_absences"] = {s_: [{k: o[k] for k in ("player_id", "player", "status", "category", "long_absence")}
                                       for o in v if o["show_main"]] for s_, v in important.items()}
    lite["markets"] = game_markets[0]["markets"] if len(game_markets) == 1 else None
    lite["scenarios"] = [{"label": x["label"], "conditions": x["conditions"], "weight": x["weight"],
                          "p_home_win": x["markets"]["p_home_win"], "proj_home": x["markets"]["proj_home"],
                          "proj_away": x["markets"]["proj_away"], "total": x["markets"]["total"]["mean"]} for x in game_markets]
    slate.append({**base, "forecast": lite})

# ------------------------------------------------------------------ players
pl_index = []
by_team_file = defaultdict(dict)
season_played = season[season.played == 1]
for pid in sorted(player_refs):
    cur_tid = next((g_["home_team_id"] if u["home"] else g_["away_team_id"] for u in player_refs[pid]
                    for g_ in [next(x for x in games if x["game_id"] == u["game_id"])]), None)
    s_all = season_played[season_played.player_id == pid].sort_values("game_date_et")
    s = s_all[s_all.team_id == cur_tid]          # never present another team's stats as current
    other = s_all[s_all.team_id != cur_tid]
    last10 = [{"date": x.game_date_et, "game_id": x.game_id, "min": r(x.minutes, 1), "pts": int(x.pts), "reb": int(x.reb),
               "ast": int(x.ast), "fg3m": int(x.fg3m), "fga": int(x.fga), "fgm": int(x.fgm), "fg3a": int(x.fg3a),
               "started": int(x.started)} for x in s.tail(10).itertuples()]
    avg = {k: r(s[k].mean(), 1) for k in ("minutes", "pts", "reb", "ast", "fg3m", "fga", "fgm", "fg3a")} if len(s) else {}
    hist = [dict(x) for x in c.execute("""SELECT game_id, market, settled_label, pred_mean, p10, p90, actual, abs_error, in_p10_p90
                                         FROM settlements WHERE player_id=? AND category='PROSPECTIVE' ORDER BY game_id""", (pid,))]
    team = player_refs[pid][0]
    acc = {}
    for h in hist:
        a_ = acc.setdefault(h["market"], {"n": 0, "abs_err": 0.0, "in": 0})
        a_["n"] += 1; a_["abs_err"] += h["abs_error"]; a_["in"] += int(h["in_p10_p90"] or 0)
    acc = {k: {"n": v["n"], "mae": r(v["abs_err"] / v["n"], 2), "cov80": r(v["in"] / v["n"], 3)} for k, v in acc.items()}
    info = {"player_id": pid, "player": pname(pid), "pos": (names.get(pid) or {}).get("position"),
            "team": TEAM.get(cur_tid, {}).get("tri"), "games_2026_27": int(len(s)), "season_avg": avg,
            "games_other_team_2026_27": int(len(other)), "accuracy": acc,
            "last10": last10, "upcoming": player_refs[pid], "prospective_results": hist}
    by_team_file[info["team"] or "FA"][pid] = info
    pl_index.append({"player_id": pid, "player": info["player"], "team": info["team"] or "FA", "pos": info["pos"]})
for tri, d in by_team_file.items():      # one file per team keeps the published file count small
    json.dump(d, open(os.path.join(OUT, "players", f"{tri}.json"), "w"), separators=(",", ":"))
json.dump(pl_index, open(os.path.join(OUT, "players", "index.json"), "w"), separators=(",", ":"))

# ------------------------------------------------------------------ V56 teams: roster, moves and style of play
from nba_platform.roster.team_report import build as _team_report
json.dump({"generated_at": NOW.isoformat(timespec="seconds"),
           **_team_report(c, season, TEAM, pname, TX, NOW, TEAM_BOX_AT)},
          open(os.path.join(OUT, "teams.json"), "w"), separators=(",", ":"), default=float)

# ------------------------------------------------------------------ results (categories never mixed)
def settled(cn, cat):
    S = pd.read_sql("SELECT * FROM settlements WHERE category=?", cn, params=(cat,))
    if not len(S):
        return {"games": 0}
    P = S[S.component != "GAME"]
    by = P.groupby("market").agg(n=("abs_error", "size"), mae=("abs_error", "mean"), cov80=("in_p10_p90", "mean")).round(3)
    G = S[S.component == "GAME"].pivot_table(index="game_id", columns="market", values=["pred_mean", "p10", "p90", "actual"], aggfunc="first")
    games_ = []
    for gid in G.index:
        gg = c.execute("SELECT * FROM games WHERE game_id=?", (gid,)).fetchone()
        games_.append({"game_id": gid, "date_et": gg["game_date_et"], "home": TEAM[gg["home_team_id"]]["tri"],
                       "away": TEAM[gg["away_team_id"]]["tri"], "final_home": gg["home_score"], "final_away": gg["away_score"],
                       "pred_margin": r(G.loc[gid, ("pred_mean", "MARGIN")], 1), "margin_p10": r(G.loc[gid, ("p10", "MARGIN")], 0),
                       "margin_p90": r(G.loc[gid, ("p90", "MARGIN")], 0), "pred_total": r(G.loc[gid, ("pred_mean", "TOTAL")], 1),
                       "total_p10": r(G.loc[gid, ("p10", "TOTAL")], 0), "total_p90": r(G.loc[gid, ("p90", "TOTAL")], 0),
                       "p_home_win": r(G.loc[gid, ("pred_mean", "HOME_WIN")], 3), "home_won": bool(G.loc[gid, ("actual", "HOME_WIN")])})
    return {"games": int(S.game_id.nunique()), "by_market": by.reset_index().to_dict("records"), "game_results": games_,
            "settle_methods": S.groupby("settle_method").size().to_dict()}

results = {"prospective": settled(c, "PROSPECTIVE"), "shadow": {}}
# ------------------------------------------------------------------ per-game results history (official boxes only)
os.makedirs(os.path.join(OUT, "results"), exist_ok=True)
_arch = os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
_settled = {r[0] for r in c.execute("SELECT DISTINCT game_id FROM settlements WHERE category='PROSPECTIVE'")}
hist_index = []
from nba_platform.results.finals import final_boxes as _final_boxes, source_text as _source_text
_FINALS = _final_boxes(D)
if _FINALS:
    from nba_platform.core.timeutil import iso_duration_minutes as _mins
    for gid, b in _FINALS.items():
        if gid not in _settled or int(b.get("gameStatus", 0)) != 3:
            continue
        sets = {(x["player_id"], x["market"]): x for x in map(dict, c.execute(
            "SELECT player_id, market, pred_mean, p10, p90, actual, settled_at, snapshot_id FROM settlements WHERE game_id=? AND category='PROSPECTIVE'", (gid,)))}
        snap_id = next(iter(sets.values()))["snapshot_id"] if sets else None
        snap_row = c.execute("SELECT created_at, refresh_window FROM forecast_snapshots WHERE snapshot_id=?", (snap_id,)).fetchone() if snap_id else None
        teams_ = {}
        for side in ("homeTeam", "awayTeam"):
            t = b[side]
            pls = []
            for pp in t["players"]:
                st = pp.get("statistics") or {}
                pid = f"P{pp['personId']}"
                played = str(pp.get("played", "0")) == "1"
                g_ = lambda k: st.get(k, 0) or 0
                row = {"player_id": pid, "player": f"{pp.get('firstName', '')} {pp.get('familyName', '')}".strip() or pname(pid),
                       "starter": None if pp.get("starter") is None else str(pp.get("starter")) == "1",
                       "played": played, "dnp_reason": None if played else (pp.get("notPlayingReason") or pp.get("status")),
                       "min": r(_mins(st.get("minutes")), 1), "pts": g_("points"), "reb": g_("reboundsTotal"), "ast": g_("assists"),
                       "fg3m": g_("threePointersMade"), "fgm": g_("fieldGoalsMade"), "fga": g_("fieldGoalsAttempted"), "fg3a": g_("threePointersAttempted")}
                row.update({"pra": row["pts"] + row["reb"] + row["ast"], "pr": row["pts"] + row["reb"], "pa": row["pts"] + row["ast"], "ra": row["reb"] + row["ast"]})
                row["forecast"] = {mk: {"mean": r(sets[(pid, mk)]["pred_mean"]), "p10": r(sets[(pid, mk)]["p10"], 1), "p90": r(sets[(pid, mk)]["p90"], 1)}
                                   for mk in ("MIN", "PTS", "REB", "AST", "3PM", "PRA") if (pid, mk) in sets}
                pls.append(row)
            teams_["home" if side == "homeTeam" else "away"] = {"team": TEAM.get(t["teamId"], {}).get("tri"), "score": int(t["score"]),
                                                               "periods": [int(x.get("score", 0)) for x in t.get("periods") or []], "players": pls}
        hs, as_ = teams_["home"]["score"], teams_["away"]["score"]
        gm = {k: sets.get(("", k)) for k in ("MARGIN", "TOTAL", "HOME_WIN")}
        rec = {"game_id": gid, "tip_utc": b.get("gameTimeUTC"), "home": teams_["home"], "away": teams_["away"],
               "winner": teams_["home"]["team"] if hs > as_ else teams_["away"]["team"], "margin_home": hs - as_, "total": hs + as_,
               "forecast": {"snapshot_id": snap_id, "created_at": snap_row[0] if snap_row else None, "window": snap_row[1] if snap_row else None,
                            "margin_home": r((gm["MARGIN"] or {}).get("pred_mean")), "total": r((gm["TOTAL"] or {}).get("pred_mean")),
                            "p_home_win": r((gm["HOME_WIN"] or {}).get("pred_mean"), 3)},
               "settlement": {"source": _source_text(b), "official": b.get("_source") == "NBA_OFFICIAL",
                              "settled_at": next(iter(sets.values()))["settled_at"] if sets else None}}
        json.dump(rec, open(os.path.join(OUT, "results", f"{gid}.json"), "w"), separators=(",", ":"))
        _all = [(p_, s_) for s_ in ("home", "away") for p_ in teams_[s_]["players"] if p_["played"]]
        _top = max(_all, key=lambda t: t[0]["pts"]) if _all else None
        rec_top = {"top_pid": _top[0]["player_id"], "top_player": _top[0]["player"], "top_pts": _top[0]["pts"],
                   "top_proj": (_top[0]["forecast"].get("PTS") or {}).get("mean")} if _top else {}
        hist_index.append({k: rec[k] for k in ("game_id", "tip_utc", "winner", "margin_home", "total")} | rec_top |
                          {"home": rec["home"]["team"], "away": rec["away"]["team"], "home_score": hs, "away_score": as_,
                           "official": b.get("_source") == "NBA_OFFICIAL"})
hist_index.sort(key=lambda x: x["tip_utc"] or "", reverse=True)
json.dump({"generated_at": NOW.isoformat(timespec="seconds"), "games": hist_index}, open(os.path.join(OUT, "results", "index.json"), "w"), separators=(",", ":"))
# V22 settlement history (permanent ledger, latest revision of each settlement). Hypothetical results only.
_lp = os.path.join(D, "odds", "settlement_ledger.db")
if os.path.exists(_lp):
    _L = sqlite3.connect(f"file:{_lp}?mode=ro", uri=True); _L.row_factory = sqlite3.Row
    try:
        _keep = ("settlement_id", "revision", "game_id", "game_date_et", "tip_utc", "home", "away", "kind", "market", "player_id",
                 "player_name", "team", "side", "line", "book", "price", "decision_captured_at", "n_captures", "projection",
                 "p_side", "p_novig_side", "actual", "outcome", "result_source", "settled_at", "return_per_unit", "brier", "proj_error")
        _rows = [{k: r[k] for k in _keep} for r in _L.execute("SELECT * FROM ledger_current ORDER BY tip_utc DESC, game_id, kind, market")]
        _sc = [r for r in _rows if r["outcome"] in ("WIN", "LOSS", "PUSH")]
        _summ = {"n": len(_rows), "by_outcome": {k: sum(1 for r in _rows if r["outcome"] == k) for k in ("WIN", "LOSS", "PUSH", "VOID")},
                 "units_hypothetical": round(sum(r["return_per_unit"] or 0 for r in _sc), 2),
                 "roi_hypothetical": round(sum(r["return_per_unit"] or 0 for r in _sc) / len(_sc), 4) if _sc else None,
                 "revisions": _L.execute("SELECT COUNT(*) FROM ledger WHERE revision > 1").fetchone()[0],
                 "note": "Cada línea de cada casa aparece con sus dos lados; no son apuestas realizadas. El rendimiento es hipotético: "
                         "1 unidad al lado que el modelo valora por encima de la probabilidad no-vig, a la primera cuota pregame. "
                         "Una probabilidad alta no significa que la apuesta sea rentable."}
        json.dump({"generated_at": NOW.isoformat(timespec="seconds"), "summary": _summ, "rows": _rows},
                  open(os.path.join(OUT, "results", "settlements.json"), "w"), separators=(",", ":"), default=float)
    finally:
        _L.close()
json.dump({"generated_at": NOW.isoformat(timespec="seconds"),
           "note": "pregame props of the primary scenario; DATA state, MARKET state and root causes counted per prop",
           "games": sorted(({"game_id": k, **{kk: (dict(vv) if isinstance(vv, defaultdict) else vv) for kk, vv in v.items()}}
                            for k, v in DIAG.items()), key=lambda x: x["tip_utc"])},
          open(os.path.join(OUT, "diagnostics.json"), "w"), indent=1)
for f in sorted(os.listdir(os.path.join(D, "live"))):
    if f.startswith("shadow_") and f.endswith(".db"):
        results["shadow"][f[7:-3]] = settled(db(os.path.join(D, "live", f)), "SHADOW")
champ = [x for x in REG["STACK"] if x.get("role") == "CHAMPION"][-1]
results["historical"] = {
    "champion": champ["name"],
    "calibration": [x for x in REG["NBA_PROB_CALIBRATION_V2"] if x.get("role") == "PUBLISHED_LAYER"][-1]["walk_forward"],
    "minutes_blowout_challenger": [x for x in REG["NBA_MINUTES_ENGINE_V1"] if "BLOWOUT_GD" in str(x.get("version"))][-1]["walk_forward"],
    "challengers": [{"name": x["name"], "role": x["role"], "since": x.get("since")} for x in REG["STACK"] if x.get("role") == "SHADOW"],
    "play_rates": {"fitted_through": PR["fitted_through"], "rates": PR["rates"], "validation_2026_27": PR["validation_2026_27"]}}
GV = os.path.join(ROOT, "docs", "validation", "game_markets_v8.json")
if os.path.exists(GV):
    gv = json.load(open(GV))
    results["historical"]["game_markets_v8"] = {k: {x: v[x] for x in ("n_games", "dates", "moneyline", "spread", "total", "team_totals", "cohorts")}
                                                for k, v in gv.items() if k.split("|")[0] in ("STACK_V2_ENV", "STACK_V3_SIGMA", "STACK_V4_BLOWOUT")
                                                and k.split("|")[1] == "v3"}
V9R = os.path.join(ROOT, "docs", "validation", "v9_research.json")
if os.path.exists(V9R):
    v9 = json.load(open(V9R))
    results["historical"]["v9_research"] = {k: v9[k] for k in ("minutes_audit", "props_error_decomposition", "totals_decomposition",
                                                               "game_challengers", "injury_context", "team_totals", "correlations",
                                                               "minutes_challenger_profile_recal") if k in v9}
V10R = os.path.join(ROOT, "docs", "validation", "v10_report.json")
if os.path.exists(V10R):
    results["historical"]["v10"] = json.load(open(V10R))
# prospective (real frozen snapshots only): per-model paired comparison and forecast age
try:
    from nba_platform.eval.prospective import models as _pm, window_age as _wa
    _dbs = {champ["name"]: os.path.join(D, "live", "prospective.db"),
            **{os.path.basename(p_)[7:-3]: p_ for p_ in sorted(glob.glob(os.path.join(D, "live", "shadow_*.db")))}}
    results["prospective_models"] = _pm(_dbs, champ["name"])
    _roles = {x.get("name"): x.get("role") for x in REG["STACK"] if x.get("name")}
    for _n, _v in results["prospective_models"].items():
        _v["role"] = "CHAMPION" if _n == champ["name"] else _roles.get(_n, "SHADOW")
    results["window_age"] = _wa(os.path.join(D, "live", "prospective.db"))
except Exception as e:      # never block the export
    results["prospective_models"] = {"error": f"{type(e).__name__}: {e}"}
LS = os.path.join(D, "odds", "ledger_summary.json")
results["market_ledger"] = json.load(open(LS)) if os.path.exists(LS) else None      # aggregates only, no prices
GR = os.path.join(D, "odds", "market_gate_report.json")
results["market_gate"] = json.load(open(GR)) if os.path.exists(GR) else None
json.dump(results, open(os.path.join(OUT, "results.json"), "w"), separators=(",", ":"), default=str)

live = {}
lp = os.path.join(D, "live", "live_scores.json")
if os.path.exists(lp):
    live = json.load(open(lp))
json.dump(live, open(os.path.join(OUT, "live.json"), "w"), separators=(",", ":"))
last_final = c.execute("SELECT MAX(game_date_et) FROM games WHERE status=3").fetchone()[0]
inj_last = c.execute("SELECT MAX(report_ts), MAX(observed_at) FROM injury_status WHERE origin='OFFICIAL'").fetchone()
def _official_stats():
    try:
        import importlib.util as _iu
        _sp = _iu.spec_from_file_location("_health", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci", "health.py"))
        _h = _iu.module_from_spec(_sp); _sp.loader.exec_module(_h)
        return _h.official_stats_lag(D, NOW)
    except Exception as e:  # noqa: BLE001  never blocks the export
        return {"error": repr(e)[:200]}


meta = {"generated_at": NOW.isoformat(timespec="seconds"), "champion": champ["name"],
        "calibration": CAL.get("version"), "results_through": last_final,
        "latest_injury_report": {"report_ts": inj_last[0], "captured_at": inj_last[1]},
        "snapshots_total": c.execute("SELECT COUNT(*) FROM forecast_snapshots").fetchone()[0],
        "sportsbook_lines": {"status": ("OK" if opportunities else "NO_MARKET_DATA"),
                             "providers": (ODDS_STATUS or {}).get("providers"), "checked_at": (ODDS_STATUS or {}).get("generated_at"),
                             "market_gate": {k: v.get("status") for k, v in GATE.items()} or "NOT_VALIDATED_VS_MARKET"},
        "calibration_params": {"version": CAL.get("version"), "markets": {k: {x: v[x] for x in ("a", "b", "c")} for k, v in CAL["markets"].items()},
                               "eps": 1e-4, "valid_for": "half-point lines; fitted on lines within the model fair line +-1..6"}, "integrity": {"team_mismatch": len(integrity["team_mismatch"]),
                                                 "post_tip_snapshots_exported": integrity["post_tip_snapshot"]},
        "dates": dates,
        # where the latest cycle's inputs came from: FULL | BROWSER_CAPTURE | DEGRADED (stale history) | UNAVAILABLE
        "data_source": (json.load(open(os.path.join(D, "live", "data_source.json")))
                        if os.path.exists(os.path.join(D, "live", "data_source.json")) else None),
        "history_through": c.execute("SELECT MAX(game_date_et) FROM games WHERE status=3").fetchone()[0],
        # V49: newest OFFICIAL box + play-by-play in the archive (what the model's rates contain) vs finished games
        "official_stats": _official_stats(),
        "rosters": {"verified_through_boxes": {TEAM[t]["tri"]: v for t, v in sorted(TEAM_BOX_AT.items()) if t in TEAM},
                    "official_roster_captured_at": ROSTER_AT, "official_roster_players": ROSTER_N,
                    "teams_with_official_roster": len({e.team_id for v in BOOK.evidence.values() for e in v if e.source == "ROSTER"}),
                    "players_with_official_evidence": len(BOOK.evidence),
                    "movements_detected": len(MOVES),
                    "movements": [{"player_id": k, "player": pname(k), "from": TEAM.get(v["from_team"], {}).get("tri"),
                                   "to": TEAM.get(v["to_team"], {}).get("tri"), "evidence": v["evidence"], "since": v["since"]}
                                  for k, v in sorted(MOVES.items(), key=lambda kv: kv[1]["since"], reverse=True)[:40]],
                    "games_roster_uncertain": sum(1 for g_ in slate if ((g_.get("forecast") or {}).get("validity") or {}).get("status") == "ROSTER_UNCERTAIN")},
        # finished games still waiting for an official box score (retried every cycle; never marked complete without it)
        "results_backlog": [{"game_id": r_[0], "tip_utc": r_[1], "home": TEAM.get(r_[2], {}).get("tri"), "away": TEAM.get(r_[3], {}).get("tri"),
                             "attempts": sum(1 for q_ in DQ if q_["cycle_at"] > r_[1]),
                             "final_score": {k: SCORES[r_[0]][k] for k in ("home", "away", "source")} if r_[0] in SCORES else None}
                            for r_ in c.execute("""SELECT game_id, tip_utc, home_team_id, away_team_id FROM games WHERE status != 3 AND tip_utc < ?
                                                   ORDER BY tip_utc""", ((NOW - timedelta(hours=3)).isoformat(),))],
        "reliability": {"rule": "DATA VALID = operational integrity of the pregame projection only (not betting value); MARKET = quote "
                                "verification; MODEL VALIDATED only with prospective evidence (Model Performance)",
                        "props": dict(REL_COUNT["props"]), "game_markets": dict(REL_COUNT["game_markets"]),
                        "props_market": dict(REL_COUNT["props_market"]), "game_markets_market": dict(REL_COUNT["game_markets_market"]),
                        "props_data_and_market": dict(REL_COUNT["props_both"]),
                        "prop_codes": {k: {"n": v, "text": REL.TXT.get(k, k)} for k, v in sorted(REL_COUNT["prop_codes"].items(), key=lambda x: -x[1])},
                        "prop_uncertainty": {k: {"n": v, "text": REL.TXT.get(k, k)} for k, v in sorted(REL_COUNT["prop_uncertainty"].items(), key=lambda x: -x[1])},
                        "model_evidence": MODEL_EVIDENCE,
                        "projection_error": (json.load(open(_pes)).get("projection_error") or {}) if os.path.exists(_pes) else {},
                        "root_causes": dict(REL_COUNT["root_causes"]),
                        "root_cause_note": "props counted once per cause they have; 'titulares anunciados pero no procesados' cannot occur: "
                                           "no authorized cloud source publishes starters (cdn.nba.com refuses GitHub runners)"},
        "credits": _CREDITS,
        "odds_validation": {"checked": ODDS_VAL["checked"], "displayed": ODDS_VAL["displayed"],
                            "rejected": {REJECT[k]: v for k, v in ODDS_VAL["rejected"].items()},
                            "caution": {REL.TXT[k]: v for k, v in ODDS_VAL["caution"].items()}},
        "odds_audit": (json.load(open(os.path.join(D, "odds", "odds_audit.json")))
                       if os.path.exists(os.path.join(D, "odds", "odds_audit.json")) else None)}
json.dump(meta, open(os.path.join(OUT, "meta.json"), "w"), indent=1)
# prospective props audit (aggregates only)
for _f in ("starters_audit.json", "starters_audit_v12.json", "performance_report.json", "performance_nov24_30.json",
           "actions_audit.json", "lines_report.json", "a2_compare.json", "a2_tracking.json", "v43_prereg.json", "v43_diag.json", "v17_compare.json", "v47_accuracy.json", "v48_integrity.json", "v48_experiments.json", "v49_research.json", "v18_compare.json", "v18b_compare.json", "v53_c2_compare.json", "starters_audit_v18b.json", "v58_tracking.json"):          # V23/V24 aggregates; V40 daily line coverage (counts only) (no licensed prices: top errors carry projections and box stats only)
    if os.path.exists(os.path.join(D, "live", _f)):
        _sh0 = __import__("shutil"); _sh0.copyfile(os.path.join(D, "live", _f), os.path.join(OUT, _f))
# V51 full Monte Carlo walk-forward V14 / V18 / V18-B (research, aggregates only; committed under docs/validation/v51)
_v51 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "validation", "v51", "v51_full_mc.json")
if os.path.exists(_v51):
    __import__("shutil").copyfile(_v51, os.path.join(OUT, "v51_full_mc.json"))

# V53 Over/Under bias by player role (research, aggregates only; committed under docs/validation/v53)
for _f in ("v53_role_mc.json", "v53_role_lines.json"):
    _p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "validation", "v53", _f)
    if os.path.exists(_p):
        __import__("shutil").copyfile(_p, os.path.join(OUT, _f))
_sc = os.path.join(D, "live", "schedule_check.json")                    # V38/V40 schedule verification + discovered games
if os.path.exists(_sc):
    _scj = json.load(open(_sc))
    _scj.pop("highlightly_events", None)
    json.dump(_scj, open(os.path.join(OUT, "schedule_check.json"), "w"), indent=1)
_rdir = os.path.join(D, "live", "reports")                               # V26 per-date reports (never overwritten)
if os.path.isdir(_rdir):
    __import__("shutil").copytree(_rdir, os.path.join(OUT, "reports"), dirs_exist_ok=True)
_lck = os.path.join(D, "live", "ledger_checks.jsonl")
if os.path.exists(_lck):                                                  # V24 ledger write checks under the branch ruleset
    _ls = [json.loads(l) for l in open(_lck) if l.strip()]
    json.dump({"checks": _ls[-20:], "n": len(_ls), "all_ok": all(x.get("ok") for x in _ls)}, open(os.path.join(OUT, "ledger_checks.json"), "w"), indent=1)
# V26 status of the protected ledger: VERIFIED only after a REAL write made under the branch ruleset (active since
# 2026-12-01T04:30:15Z) passed every check; FAILED if the latest such check failed; PENDING otherwise
LEDGER_PROTECTED_SINCE = "2026-12-01T04:30:15+00:00"
_lc_all = [json.loads(l) for l in open(_lck) if l.strip()] if os.path.exists(_lck) else []
_lc_prot = [x for x in _lc_all if x.get("at", "") >= LEDGER_PROTECTED_SINCE]
LEDGER_STATUS = {"protected_since": LEDGER_PROTECTED_SINCE, "writes_under_protection": len(_lc_prot),
                 "state": ("FAILED" if _lc_prot and not _lc_prot[-1].get("ok") else "VERIFIED" if any(x.get("ok") for x in _lc_prot) else "PENDING"),
                 "last": _lc_prot[-1] if _lc_prot else None}
json.dump(LEDGER_STATUS, open(os.path.join(OUT, "ledger_status.json"), "w"), indent=1)
_lst = os.path.join(D, "odds", "lineups_status.json")
if os.path.exists(_lst):
    __import__("shutil").copyfile(_lst, os.path.join(OUT, "lineups_status.json"))
if os.path.exists(os.path.join(D, "live", "props_audit.json")):
    import shutil as _sh0
    _sh0.copyfile(os.path.join(D, "live", "props_audit.json"), os.path.join(OUT, "performance.json"))
# freely licensed player photos (URLs + author + license only; images stay on Wikimedia Commons)
if os.path.exists(os.path.join(D, "media", "photos.json")):
    os.makedirs(os.path.join(OUT, "media"), exist_ok=True)
    import shutil as _sh
    _sh.copyfile(os.path.join(D, "media", "photos.json"), os.path.join(OUT, "media", "photos.json"))
opportunities.sort(key=odds_rank.sort_key)
json.dump({"generated_at": meta["generated_at"], "status": meta["sportsbook_lines"]["status"],
           "rows": opportunities[:600], "n_total": len(opportunities)},
          open(os.path.join(OUT, "opportunities.json"), "w"), separators=(",", ":"))
json.dump({"generated_at": meta["generated_at"], "games": slate}, open(os.path.join(OUT, "slate.json"), "w"), separators=(",", ":"))
print(json.dumps({**meta, "games": len(slate), "players": len(pl_index), "team_mismatch_list": integrity["team_mismatch"][:10]}, indent=1))
