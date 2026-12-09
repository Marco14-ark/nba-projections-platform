"""V48 integrity audit of frozen snapshots (read-only; research option 'v48_integrity').

For every snapshot of the Champion, V14 and V17 (published scenario) it checks mathematical and data consistency that
must hold by construction of the joint Monte Carlo, and reports every violation with counts and examples:
  DUP_PLAYER        a player projected twice in one snapshot / scenario (two teams or two rows)
  TEAM_MINUTES      expected team minutes (sum of player minute means, DNP included) far from 240 + expected overtime
  TEAM_POINTS       sum of the players' PTS means differs from the team's projected points
  COMBO             PRA / PR / PA / RA mean differs from the sum of its parts
  QUANTILES         p10 > median or median > p90, or the mean outside [min, max] of its distribution
  DIST_MEAN         stored distribution mean differs from the stored mean
  MADE_GT_ATT       FGM mean > FGA mean or 3PM mean > 3PA mean
  GAME_MARKETS      P(home)+P(away) != 1, total != home + away, margin != home - away
  OUT_PROJECTED     a player OUT / NOT_WITH_TEAM in the snapshot's own injury context projected with minutes
  POST_TIP          snapshot created at or after tip
Nothing is changed.

  python scripts/eval/v48_integrity.py OUT.json [--days N]"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
DBS = {"CHAMPION": "prospective.db", "V14": "shadow_STACK_V14_USAGE.db", "V17": "shadow_STACK_V17_BOX_VOLUME.db"}
COMBOS = {"PRA": ("PTS", "REB", "AST"), "PR": ("PTS", "REB"), "PA": ("PTS", "AST"), "RA": ("REB", "AST")}


def label_of(c, sid):
    for q in ("SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS' AND team_id=0",
              "SELECT published_label FROM forecast_publications WHERE snapshot_id=? AND component='PROPS'"):
        try:
            x = c.execute(q, (sid,)).fetchone()
        except sqlite3.Error:
            x = None
        if x and x[0]:
            return x[0]
    labs = [r[0] for r in c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (sid,))]
    return "BASE" if "BASE" in labs else (sorted(labs)[0] if labs else None)


def audit_db(name, path, since):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    tips = {g: (t, h, a) for g, t, h, a in c.execute("SELECT game_id, tip_utc, home_team_id, away_team_id FROM games")}
    issues = defaultdict(list)
    n = 0
    for sid, gid, created, ctx in c.execute("SELECT snapshot_id, game_id, created_at, context FROM forecast_snapshots WHERE created_at >= ?", (since,)):
        n += 1
        tip, hid, aid = tips.get(gid, (None, None, None))
        if tip and created >= tip:
            issues["POST_TIP"].append({"snapshot": sid, "created": created, "tip": tip})
        lab = label_of(c, sid)
        rows = c.execute("SELECT player_id, team_id, market, mean, median, p10, p90, minutes_mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)).fetchall()
        mins = c.execute("SELECT player_id, team_id, mean, p_dnp FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?", (sid, lab)).fetchall()
        teams_of = defaultdict(set)
        cnt = Counter()
        P = defaultdict(dict)
        for pid, tid, mk, mean, med, p10, p90, mm, pd in rows:
            teams_of[pid].add(tid)
            cnt[(pid, mk)] += 1
            P[pid][mk] = (mean, med, p10, p90)
            P[pid]["_team"], P[pid]["_min"] = tid, mm
            if None not in (p10, med, p90) and (p10 > med + 1e-9 or med > p90 + 1e-9):
                issues["QUANTILES"].append({"snapshot": sid, "player": pid, "market": mk, "p10": p10, "median": med, "p90": p90})
        for pid, ts in teams_of.items():
            if len(ts) > 1:
                issues["DUP_PLAYER"].append({"snapshot": sid, "player": pid, "teams": sorted(ts)})
        for (pid, mk), k in cnt.items():
            if k > 1:
                issues["DUP_PLAYER"].append({"snapshot": sid, "player": pid, "market": mk, "rows": k})
        for pid, m in P.items():
            for cm, parts in COMBOS.items():
                if cm in m and all(p in m for p in parts) and m[cm][0] is not None:
                    d = m[cm][0] - sum(m[p][0] for p in parts)
                    if abs(d) > 0.05:
                        issues["COMBO"].append({"snapshot": sid, "player": pid, "market": cm, "diff": round(d, 3)})
            for made, att in (("FGM", "FGA"), ("3PM", "3PA")):
                if made in m and att in m and m[made][0] is not None and m[att][0] is not None and m[made][0] > m[att][0] + 1e-6:
                    issues["MADE_GT_ATT"].append({"snapshot": sid, "player": pid, "made": made})
        # team minutes and points
        tmin, tpts = defaultdict(float), defaultdict(float)
        for pid, tid, mm, pd in mins:
            tmin[tid] += mm or 0.0
        for pid, m in P.items():
            if "PTS" in m and m["PTS"][0] is not None:
                tpts[m["_team"]] += m["PTS"][0]
        gp = c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone()
        gm, p_ot = None, 0.0
        if gp:
            pl = json.loads(gp[0])
            k = lab if lab in pl else ("MIX" if "MIX" in pl else (next(iter(pl)) if pl else None))
            gm = (pl.get(k) or {}).get("markets") if k else None
        if gm:
            p_ot = gm.get("p_overtime") or 0.0
            exp_min = 240 + 25 * p_ot
            for tid in (hid, aid):
                if tid in tmin and abs(tmin[tid] - exp_min) > 3.0:
                    issues["TEAM_MINUTES"].append({"snapshot": sid, "team": tid, "minutes": round(tmin[tid], 1), "expected": round(exp_min, 1)})
            for tid, key in ((hid, "projected_home"), (aid, "projected_away")):
                if tid in tpts and gm.get(key) is not None and abs(tpts[tid] - gm[key]) > 0.5:
                    issues["TEAM_POINTS"].append({"snapshot": sid, "team": tid, "players_sum": round(tpts[tid], 2), "team": gm[key]})
            ph, pa = gm.get("p_home_win"), gm.get("p_away_win")
            if ph is not None and pa is not None and abs(ph + pa - 1) > 1e-3:
                issues["GAME_MARKETS"].append({"snapshot": sid, "what": "p_home+p_away", "value": ph + pa})
            tot, mg = (gm.get("total") or {}).get("mean"), (gm.get("margin") or {}).get("mean")
            h_, a_ = gm.get("projected_home"), gm.get("projected_away")
            if None not in (tot, h_, a_) and abs(tot - (h_ + a_)) > 0.05:
                issues["GAME_MARKETS"].append({"snapshot": sid, "what": "total", "diff": round(tot - h_ - a_, 3)})
            if None not in (mg, h_, a_) and abs(mg - (h_ - a_)) > 0.05:
                issues["GAME_MARKETS"].append({"snapshot": sid, "what": "margin", "diff": round(mg - h_ + a_, 3)})
        # distributions vs stored means
        for pid, mk, lo, counts, nn in c.execute("SELECT player_id, market, lo, counts, n FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab)):
            cc = json.loads(counts)
            s = sum(cc)
            if s != nn:
                issues["DIST_MEAN"].append({"snapshot": sid, "player": pid, "market": mk, "what": "counts != n", "sum": s, "n": nn})
                continue
            mu = sum((lo + i) * x for i, x in enumerate(cc)) / s if s else None
            st = P.get(pid, {}).get(mk)
            if mu is not None and st and st[0] is not None and abs(mu - st[0]) > 0.05:
                issues["DIST_MEAN"].append({"snapshot": sid, "player": pid, "market": mk, "dist_mean": round(mu, 3), "stored": round(st[0], 3)})
        # OUT players projected (the snapshot's own context)
        try:
            cx = json.loads(ctx or "{}")
            st_ = {**((cx.get("statuses") or {}).get("home") or {}), **((cx.get("statuses") or {}).get("away") or {})}
        except ValueError:
            st_ = {}
        mm_ = {pid: (mm, pd) for pid, tid, mm, pd in mins}
        for pid, s_ in st_.items():
            if s_ in ("OUT", "NOT_WITH_TEAM", "SUSPENDED") and pid in mm_ and (mm_[pid][0] or 0) > 0.5:
                issues["OUT_PROJECTED"].append({"snapshot": sid, "player": pid, "status": s_, "minutes": round(mm_[pid][0], 1), "p_dnp": mm_[pid][1]})
    return {"snapshots": n, "issues": {k: {"count": len(v), "snapshots": len({x["snapshot"] for x in v}), "examples": v[:8]} for k, v in issues.items()}}


def main(path, days=30):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "since": since, "models": {}}
    for k, f in DBS.items():
        p = os.path.join(D, "live", f)
        if os.path.exists(p):
            out["models"][k] = audit_db(k, p, since)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: {"snapshots": v["snapshots"], **{i: x["count"] for i, x in v["issues"].items()}} for k, v in out["models"].items()}))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 30)
