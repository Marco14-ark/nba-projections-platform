"""V39: impact of each doubtful player in a CONDITIONAL publication (display only; frozen scenarios unchanged)."""
SIG_SWING_PTS, SIG_MIN = 1.0, 15.0     # V39: a doubtful player matters if a teammate moves >= 1 point or they play >= 15 min


def scenario_impact(pscen, plabels, players, pname=lambda p: p):
    """For each doubtful player of a CONDITIONAL publication: the largest change in a teammate's projected points
    between the scenario where they play and the one where they are out (all other conditions equal), and their own projected
    minutes. Display only: the frozen scenarios are not changed."""
    pts = {(p["player_id"], p["scenario"]): (p["markets"].get("PTS") or {}).get("mean") for p in players.values()}
    mins = {(p["player_id"], p["scenario"]): (p["minutes"] or {}).get("mean") for p in players.values()}
    cond = {lb: dict((pscen.get(lb) or {}).get("conditions") or {}) for lb in plabels}
    out = {}
    for lb1 in plabels:
        for lb2 in plabels:
            c1, c2 = cond[lb1], cond[lb2]
            diff = [x for x in set(c1) | set(c2) if c1.get(x) != c2.get(x)]
            if len(diff) != 1 or c1.get(diff[0]) != "PLAYS" or c2.get(diff[0]) != "OUT":
                continue
            x = diff[0]
            swing, who = 0.0, None
            for (pid, lb), v in pts.items():
                if lb == lb1 and pid != x and v is not None and pts.get((pid, lb2)) is not None and abs(pts[(pid, lb2)] - v) > swing:
                    swing, who = abs(pts[(pid, lb2)] - v), pid
            o = out.setdefault(x, {"player_id": x, "player": pname(x), "proj_min": mins.get((x, lb1)), "max_swing_pts": 0.0, "swing_player": None})
            if swing > o["max_swing_pts"]:
                o["max_swing_pts"], o["swing_player"] = round(swing, 2), pname(who) if who else None
    for o in out.values():
        o["significant"] = o["max_swing_pts"] >= SIG_SWING_PTS or (o["proj_min"] or 0) >= SIG_MIN
        o["proj_min"] = round(o["proj_min"], 1) if o["proj_min"] is not None else None
    return sorted(out.values(), key=lambda o: -o["max_swing_pts"])
