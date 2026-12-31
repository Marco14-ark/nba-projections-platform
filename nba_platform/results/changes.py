"""V56 why a projection moved: the current frozen snapshot against the previous and the first one of the same game.

Read-only, from stored values. The change in points is split exactly into minutes (minutes change x earlier points per
minute) and rate (everything else per minute: usage, shots, efficiency, opponent, game script). The causes listed are the
inputs that really differ between the two snapshots; when several changed together their shares are not invented."""
from __future__ import annotations

import json

MKTS = ("PTS", "REB", "AST", "3PM", "PRA", "FGA")


def _load(c, snap, label=None):
    q = c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (snap["snapshot_id"],)).fetchall()
    labs = {x[0] for x in q}
    lab = label if label in labs else "MIX" if "MIX" in labs else "BASE" if "BASE" in labs else min(labs, default=None)
    out = {}
    for pid, mk, mean, mins, dnp in c.execute(f"""SELECT player_id, market, mean, minutes_mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=?
                                             AND market IN ({','.join('?' * len(MKTS))})""", (snap["snapshot_id"], lab, *MKTS)):
        o = out.setdefault(pid, {"MIN": mins or 0.0, "p_dnp": dnp or 0.0})
        o[mk] = mean
    return out


def _causes(old, new, pname) -> dict:
    a, b = json.loads(old["context"]), json.loads(new["context"])
    ha, hb = json.loads(old["hashes"] or "{}"), json.loads(new["hashes"] or "{}")
    res = {}
    for side in ("home", "away"):
        sa, sb = (a.get("statuses") or {}).get(side) or {}, (b.get("statuses") or {}).get(side) or {}
        st = [{"player_id": p, "player": pname(p), "from": sa.get(p), "to": sb.get(p)} for p in sorted(set(sa) | set(sb)) if sa.get(p) != sb.get(p)
              and not (sa.get(p) is None and sb.get(p) == "AVAILABLE") and not (sb.get(p) is None and sa.get(p) == "AVAILABLE")]
        fa = set(((a.get("scenarios") or {}).get(side) or [{}])[0].get("starters") or [])
        fb = set(((b.get("scenarios") or {}).get(side) or [{}])[0].get("starters") or [])
        ra = {x for x in ((a.get("available") or {}).get(side) or [])} | set((a.get(side) or {}).get("out") or [])
        rb = {x for x in ((b.get("available") or {}).get(side) or [])} | set((b.get(side) or {}).get("out") or [])
        ca, cb = (a.get("confirmed_starters") or {}).get(side), (b.get("confirmed_starters") or {}).get(side)
        res[side] = {"status": st, "starters_in": [pname(x) for x in sorted(fb - fa)], "starters_out": [pname(x) for x in sorted(fa - fb)],
                     "lineup_confirmed": bool(cb and not ca), "roster_in": [pname(x) for x in sorted(rb - ra)], "roster_out": [pname(x) for x in sorted(ra - rb)]}
    res["model_inputs_changed"] = ha.get("MODEL") != hb.get("MODEL")          # new finished games in rates / minutes histories
    return res


def compare(c, old, new, label, pname) -> dict:
    A, B = _load(c, old, label), _load(c, new, label)
    rows = {}
    for pid in set(A) & set(B):
        x, y = A[pid], B[pid]
        d = {k: round(y[k] - x[k], 2) for k in ("MIN",) + MKTS if x.get(k) is not None and y.get(k) is not None}
        if abs(d.get("PTS", 0)) < 0.3 and abs(d["MIN"]) < 0.7 and abs(d.get("PRA", 0)) < 0.5:
            continue
        ppm = (x.get("PTS") or 0) / x["MIN"] if x["MIN"] > 0 else None
        mins = round(d["MIN"] * ppm, 2) if ppm is not None else None
        rows[pid] = {"d": d, "from": {k: round(x[k], 1) for k in ("MIN", "PTS", "REB", "AST") if x.get(k) is not None},
                     "pts_from_minutes": mins, "pts_from_rate": round(d["PTS"] - mins, 2) if mins is not None and "PTS" in d else None}
    return {"at": old["created_at"], "window": old["refresh_window"], "causes": _causes(old, new, pname), "players": rows}


def projection_changes(c, g, snap, labels, pname) -> dict | None:
    prev = c.execute("SELECT * FROM forecast_snapshots WHERE game_id=? AND created_at<? ORDER BY created_at", (g["game_id"], snap["created_at"])).fetchall()
    if not prev:
        return None
    lab = labels[0] if len(labels) == 1 else None
    out = {"previous": compare(c, prev[-1], snap, lab, pname)}
    if len(prev) > 1:
        out["first"] = compare(c, prev[0], snap, lab, pname)
    return out
