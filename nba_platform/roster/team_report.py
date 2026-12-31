"""V56 the 30 teams: current roster, moves of the season and how the team really plays (observed, never adjusted by hand).

Style = official boxes of this season. For a team with an in-season trade it is split at its last trade; the split is shown
with its number of games and changes nothing in the model: V18-B reacts through who is available and each player's own
rates. `projected` = sums of the team's players in its next frozen snapshot, to compare with what it has been doing."""
from __future__ import annotations

import json

import pandas as pd

COLS = ("pts", "fga", "fg3a", "fta", "ast", "reb")


def _style(L: pd.DataFrame, poss: dict) -> dict | None:
    if not len(L):
        return None
    t = L.groupby("game_id")[list(COLS)].sum()
    p = [poss[g] for g in t.index if poss.get(g)]
    out = {"games": int(len(t)), **{k: round(float(t[k].mean()), 1) for k in COLS}}
    out["pace"] = round(sum(p) / len(p), 1) if p else None
    return out


def _leaders(L: pd.DataFrame, pname, n=5) -> list[dict]:
    if not len(L):
        return []
    L = L[L.played == 1]
    G = L.game_id.nunique()
    q = L.assign(u=L.fga + 0.44 * L.fta + L.tov).groupby("player_id").agg(u=("u", "sum"), m=("minutes", "sum"), g=("game_id", "nunique"))
    tot = q.u.sum() or 1
    return [{"player_id": i, "player": pname(i), "share": round(100 * r.u / tot, 1), "min": round(r.m / r.g, 1), "games": int(r.g)}
            for i, r in q.sort_values("u", ascending=False).head(n).iterrows()] if G else []


def build(c, season: pd.DataFrame, TEAM: dict, pname, tx: dict | None, now, box_at: dict) -> dict:
    today = now.date().isoformat()
    poss = {}
    for g in c.execute("SELECT game_id, home_poss, away_poss FROM games WHERE status=3 AND game_date_et>='2026-10-15'"):
        if g[1] and g[2]:
            poss[g[0]] = (g[1] + g[2]) / 2
    ev = (tx or {}).get("events") or []
    moves = {}
    S = season.sort_values(["game_date_et", "game_id"])
    for pid, d in S.groupby("player_id"):                       # team changes seen in the official boxes themselves
        prev = None
        for r in d.itertuples():
            if prev is not None and r.team_id != prev[0]:
                moves[(pid, prev[0], r.team_id)] = {"player_id": pid, "player": pname(pid), "from": prev[0], "to": r.team_id, "last_box": prev[1],
                                                   "first_box": r.game_date_et, "announced": None, "kind": "BOX", "ref": None, "official": True}
            prev = (r.team_id, r.game_date_et)
    for e in ev:
        k = (e["player_id"], e["from_team"], e["to_team"])
        m = moves.get(k)
        if m is None and e["kind"] == "WAIVED":
            m = next((v for (p, f, _), v in moves.items() if p == e["player_id"] and f == e["from_team"]), None)
        if m is None:
            m = moves[k] = {"player_id": e["player_id"], "player": e["player"], "from": e["from_team"], "to": e["to_team"], "last_box": None, "first_box": None}
        m.update({"announced": e["date"], "kind": e["kind"], "ref": e["ref"], "official": e["official"] or bool(m.get("first_box")), "reported": e["reported"]})
    tri = lambda t: (TEAM.get(t) or {}).get("tri")
    ml = [{**m, "from": tri(m["from"]), "to": tri(m["to"])} for m in moves.values()]
    ml.sort(key=lambda m: m.get("announced") or m.get("first_box") or "9999", reverse=True)
    teams = {}
    for tid, T in TEAM.items():
        roster = [r[0] for r in c.execute("""SELECT DISTINCT player_id FROM roster_stints WHERE team_id=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)""",
                                          (tid, today, today))]
        L = S[S.team_id == tid]
        cut = max((m["first_box"] for m in moves.values() if m.get("first_box") and tid in (m["from"], m["to"]) and m["kind"] == "TRADE"), default=None)
        nx = c.execute("""SELECT s.snapshot_id, s.created_at, g.game_id, g.tip_utc FROM forecast_snapshots s JOIN games g ON g.game_id=s.game_id
                          WHERE (g.home_team_id=? OR g.away_team_id=?) AND g.tip_utc>? ORDER BY g.tip_utc, s.created_at DESC LIMIT 1""",
                       (tid, tid, now.isoformat())).fetchone()
        proj = None
        if nx:
            labs = [x[0] for x in c.execute("SELECT DISTINCT scenario FROM prop_forecasts WHERE snapshot_id=?", (nx[0],))]
            lab = "MIX" if "MIX" in labs else "BASE" if "BASE" in labs else min(labs, default=None)
            q = dict(c.execute("SELECT market, SUM(mean) FROM prop_forecasts WHERE snapshot_id=? AND team_id=? AND scenario=? GROUP BY market", (nx[0], tid, lab)).fetchall())
            pay = json.loads((c.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (nx[0],)).fetchone() or ["{}"])[0])
            proj = {"game_id": nx[2], "tip_utc": nx[3], "snapshot_at": nx[1], "scenario": lab,
                    **{k: round(q[m], 1) for k, m in (("pts", "PTS"), ("fga", "FGA"), ("fg3a", "3PA"), ("fta", "FTA"), ("ast", "AST"), ("reb", "REB")) if q.get(m) is not None}}
            pc = (((pay.get(lab) or {}).get("sim_meta") or {}).get("pace_eff") or {}).get("poss_mean")
            if isinstance(pc, (int, float)):
                proj["pace"] = round(pc, 1)
        teams[T["tri"]] = {"team_id": tid, "name": f"{T['city']} {T['name']}", "roster_n": len(roster), "roster": sorted(({"player_id": p, "player": pname(p)} for p in roster), key=lambda x: x["player"]),
                           "verified_at": box_at.get(tid), "season": _style(L, poss), "last10": _style(L[L.game_id.isin(L.drop_duplicates("game_id").game_id.tail(10))], poss),
                           "last_trade_box": cut, "before_trade": _style(L[L.game_date_et < cut], poss) if cut else None, "after_trade": _style(L[L.game_date_et >= cut], poss) if cut else None,
                           "usage_before": _leaders(L[L.game_date_et < cut], pname) if cut else None, "usage_now": _leaders(L[L.game_date_et >= cut] if cut else L, pname),
                           "projected_next": proj}
    return {"teams": teams, "moves": ml, "coaches": (tx or {}).get("coaches") or [], "transactions_captured_at": (tx or {}).get("captured_at"),
            "transactions_source": (tx or {}).get("source"), "unresolved": (tx or {}).get("unresolved") or []}
