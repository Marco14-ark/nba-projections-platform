"""Starter audit (V23): frozen pregame starter predictions vs the real starters of the official box score.

  python scripts/eval/starters_audit.py OUT_JSON [DB]          (DB default: live/prospective.db = Champion)

Only what each snapshot contained is used (its context: scenarios[].starters, confirmed_starters, created_at); the
post-game box is used ONLY to score. Headline numbers count ONE snapshot per game (the last pregame one); the
per-window table counts each window at most once per game.

Every wrong starter (predicted starter who came off the bench, or real starter the model omitted) is classified:
  SOURCE_ERROR            the snapshot used a CONFIRMED lineup and it was still wrong
  CONFIRMED_AFTER_SNAPSHOT a confirmed lineup was published later, before tip (knowable only after the snapshot)
  INJURY_NEWS_AFTER       the predicted starter's (or a teammate's) official status changed after the snapshot
  NO_NEW_INFORMATION      nothing new was published between the snapshot and tip: a model (coach-decision) error
Minutes and PTS/REB/AST projections of the involved players are compared with the real values."""
import gzip, json, os, sqlite3, sys
from collections import defaultdict
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.sources.cdn_jsonl import iso_duration_minutes  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def official(D):
    out = {}
    p = os.path.join(D, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
    if not os.path.exists(p):
        return out
    with gzip.open(p, "rt") as f:
        for line in f:
            if not line.strip():
                continue
            b = json.loads(line)["box"]
            if int(b.get("gameStatus", 0)) != 3:
                continue
            g = {}
            for side in ("homeTeam", "awayTeam"):
                t = b[side]
                g[int(t["teamId"])] = {"tri": t.get("teamTricode"), "starters": {f"P{p['personId']}" for p in t["players"] if str(p.get("starter")) == "1"},
                                       "players": {f"P{p['personId']}": {"name": p.get("name") or f"{p.get('firstName', '')} {p.get('familyName', '')}".strip(),
                                                                         "min": iso_duration_minutes((p.get("statistics") or {}).get("minutes")) or 0.0,
                                                                         "pts": (p.get("statistics") or {}).get("points"),
                                                                         "reb": (p.get("statistics") or {}).get("reboundsTotal"),
                                                                         "ast": (p.get("statistics") or {}).get("assists")}
                                                   for p in t["players"]}}
            out[b["gameId"]] = g
    return out


def provider_postgame(D):
    """Real starters from the provider's POST-GAME five (Highlightly /lineups), for games without an official box.
    Only complete, fully identified fives; the source is labelled in every scored row."""
    p = os.path.join(D, "odds", "lineups.db")
    out = {}
    if not os.path.exists(p):
        return out
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        for gid, tid, starters, n_st, n_un in c.execute(
                "SELECT game_id, team_id, starters, n_starters, n_unidentified FROM obs WHERE phase='POSTGAME' ORDER BY observed_at"):
            s = set(json.loads(starters))
            if n_st == 5 and n_un == 0 and len(s) == 5:
                out.setdefault(gid, {})[int(tid)] = s
    except sqlite3.Error:
        pass
    c.close()
    return out


def main_scenario(sc):
    """The rotation the snapshot published as most likely (highest probability; BASE when it is the only one)."""
    if not sc:
        return None
    with_p = [s for s in sc if s.get("prob") is not None]
    return max(with_p, key=lambda s: s["prob"]) if with_p else sc[0]


def audit(D=D, db=None):
    db = db or os.path.join(D, "live", "prospective.db")
    offi = official(D)
    post = provider_postgame(D)
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    # the game list comes from the Champion DB (a shadow DB may not mark finals); the official box decides what is scored
    _m = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); _m.row_factory = sqlite3.Row
    games = {r["game_id"]: dict(r) for r in _m.execute("SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games")}
    tri = {r[0]: r[1] for r in _m.execute("SELECT team_id, tricode FROM teams")}
    _m.close()
    rows = []                                    # one row per (game, snapshot, team)
    for gid, g in games.items():
        if gid not in offi and gid not in post:
            continue
        src = "NBA oficial" if gid in offi else "Highlightly post-partido (verificado vs oficial)"
        snaps = [dict(s) for s in c.execute("SELECT snapshot_id, refresh_window, created_at, context FROM forecast_snapshots "
                                            "WHERE game_id=? AND created_at < ? ORDER BY created_at", (gid, g["tip_utc"]))]
        if not snaps:
            continue
        conf_pub = {(r["team_id"]): r["observed_at"] for r in c.execute(
            "SELECT team_id, MIN(observed_at) observed_at FROM lineup_snapshots WHERE game_id=? AND state='CONFIRMED' AND observed_at < ? GROUP BY team_id",
            (gid, g["tip_utc"]))}
        for k, s in enumerate(snaps):
            ctx = json.loads(s["context"])
            mins = defaultdict(dict)
            for r in c.execute("SELECT player_id, scenario, mean FROM minutes_forecasts WHERE snapshot_id=?", (s["snapshot_id"],)):
                mins[r["player_id"]][r["scenario"]] = r["mean"]
            props = defaultdict(dict)
            for r in c.execute("SELECT player_id, market, scenario, mean FROM prop_forecasts WHERE snapshot_id=? AND market IN ('PTS','REB','AST')",
                               (s["snapshot_id"],)):
                props[(r["player_id"], r["market"])][r["scenario"]] = r["mean"]
            pick = lambda d: d.get("MIXTURE", d.get("BASE", next(iter(d.values()), None)))
            for side, tid in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
                sc = main_scenario((ctx.get("scenarios") or {}).get(side))
                if not sc:
                    continue
                if gid in offi:
                    if tid not in offi[gid]:
                        continue
                    real = offi[gid][tid]["starters"]
                else:
                    if tid not in post[gid]:
                        continue
                    real = post[gid][tid]
                pred = set(sc["starters"])
                if len(real) != 5:
                    continue
                confirmed = bool((ctx.get("confirmed_starters") or {}).get(side))
                cp = conf_pub.get(tid)
                inj_after = {r[0] for r in c.execute("SELECT DISTINCT player_id FROM injury_status WHERE game_id=? AND team_id=? AND origin='OFFICIAL' "
                                                      "AND observed_at > ? AND observed_at < ?", (gid, tid, s["created_at"], g["tip_utc"]))}
                errs = []
                for pid in sorted((pred - real) | (real - pred)):
                    if confirmed:
                        cause = "SOURCE_ERROR"
                    elif cp and cp > s["created_at"]:
                        cause = "CONFIRMED_AFTER_SNAPSHOT"
                    elif inj_after & (pred | real):
                        cause = "INJURY_NEWS_AFTER"
                    else:
                        cause = "NO_NEW_INFORMATION"
                    act = offi[gid][tid]["players"].get(pid, {}) if gid in offi else {"name": pid}
                    pm = pick(mins.get(pid, {})) if mins.get(pid) else None
                    errs.append({"player_id": pid, "name": act.get("name"), "kind": "FALSE_STARTER" if pid in pred else "MISSED_STARTER",
                                 "cause": cause, "proj_min": pm, "real_min": act.get("min"),
                                 "min_error": (act.get("min") - pm) if (pm is not None and act.get("min") is not None) else None,
                                 "proj": {m: pick(props.get((pid, m), {})) if props.get((pid, m)) else None for m in ("PTS", "REB", "AST")},
                                 "real": {m: act.get(m.lower()) for m in ("PTS", "REB", "AST")}})
                rows.append({"game_id": gid, "date": g["game_date_et"], "team": offi[gid][tid]["tri"] if gid in offi else tri.get(tid, str(tid)),
                             "actual_source": src, "window": s["refresh_window"],
                             "snapshot_created_at": s["created_at"], "is_last": k == len(snaps) - 1, "confirmed": confirmed,
                             "confirmed_published_at": cp, "correct": len(pred & real), "errors": errs})
    c.close()
    return rows


def summarize(rows):
    def agg(rs):
        n = len(rs)
        tot = sum(r["correct"] for r in rs)
        errs = [e for r in rs for e in r["errors"]]
        me = [abs(e["min_error"]) for e in errs if e["min_error"] is not None]
        return {"team_games": n, "starters_correct": tot, "starters_total": 5 * n, "accuracy": round(tot / (5 * n), 4) if n else None,
                "perfect_lineups": sum(1 for r in rs if r["correct"] == 5),
                "false_starters": sum(1 for e in errs if e["kind"] == "FALSE_STARTER"),
                "missed_starters": sum(1 for e in errs if e["kind"] == "MISSED_STARTER"),
                "by_cause": {k: sum(1 for e in errs if e["cause"] == k and e["kind"] == "FALSE_STARTER") for k in
                             ("NO_NEW_INFORMATION", "INJURY_NEWS_AFTER", "CONFIRMED_AFTER_SNAPSHOT", "SOURCE_ERROR")},
                "mean_abs_min_error_wrong_starters": round(sum(me) / len(me), 2) if me else None}
    last = [r for r in rows if r["is_last"]]
    out = {"rule": "one snapshot per game (last pregame) for headline numbers; post-game box used only to score",
           "overall_last_snapshot": agg(last),
           "projected_only": agg([r for r in last if not r["confirmed"]]),
           "confirmed_lineups": agg([r for r in last if r["confirmed"]])}
    by_w = defaultdict(dict)
    for r in rows:                                # each window at most once per team-game (its last snapshot in that window)
        by_w[r["window"]][(r["game_id"], r["team"])] = r
    out["by_window"] = {w: agg(list(v.values())) for w, v in sorted(by_w.items())}
    out["by_team"] = {t: agg([r for r in last if r["team"] == t]) for t in sorted({r["team"] for r in last})}
    from datetime import date as _date
    by_wk = defaultdict(list)
    for r in last:                                # ISO week of the game date: is the model improving over time?
        y, w, _ = _date.fromisoformat(r["date"][:10]).isocalendar()
        by_wk[f"{y}-W{w:02d}"].append(r)
    out["by_week"] = {k: {**agg(v), "projected_only": agg([r for r in v if not r["confirmed"]])} for k, v in sorted(by_wk.items())}
    # projection impact of a wrong starter: projected minus real for the players involved (last snapshot per game)
    imp = defaultdict(list)
    for r in last:
        for e in r["errors"]:
            for m in ("PTS", "REB", "AST"):
                if e["proj"].get(m) is not None and e["real"].get(m) is not None:
                    imp[(e["kind"], m)].append(e["proj"][m] - e["real"][m])
            if e["min_error"] is not None:
                imp[(e["kind"], "MIN")].append(-e["min_error"])
    out["impact_projected_minus_real"] = {f"{k}:{m}": {"n": len(v), "mean": round(sum(v) / len(v), 2)} for (k, m), v in sorted(imp.items())}
    worst = sorted([{**e, "game_id": r["game_id"], "date": r["date"], "team": r["team"], "window": r["window"],
                     "snapshot_created_at": r["snapshot_created_at"]} for r in last for e in r["errors"] if e["kind"] == "FALSE_STARTER"],
                   key=lambda e: -abs(e["min_error"] or 0))
    out["largest_errors"] = worst[:15]
    return out


if __name__ == "__main__":
    rows = audit(D, sys.argv[2] if len(sys.argv) > 2 else None)
    s = summarize(rows)
    s["generated_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds")
    s["coverage_note"] = ("Solo se califican partidos con box score oficial (marca de titular). Los posteriores al último box "
                          "oficial no se pueden calificar todavía: cdn.nba.com rechaza a GitHub.")
    s["stack"] = (os.path.basename(sys.argv[2]).removeprefix("shadow_").rsplit(".", 1)[0]) if len(sys.argv) > 2 else "STACK_V2_ENV (Champion)"
    json.dump(s, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps({k: s[k] for k in ("overall_last_snapshot", "projected_only", "confirmed_lineups")}, indent=1))
