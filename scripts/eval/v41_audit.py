"""V41 research audit (read-only; research-audit workflow). Frozen Champion snapshots (last one before tip) of every game
with a final box (official, or verified alternate box + verified post-game fives) are compared with what happened.

Pre-registered (fixed in this file BEFORE any result was seen):
  * Experiment A (starters): A1 = last game's five, replacing unavailable players by the rest in order of the Champion's
    projected minutes; A2 = start rate over the team's last 5 games where the player was available (recency
    weights 0.8^k), ties by Champion projected minutes. Success: starter accuracy >= Champion + 1 pp with the
    game-clustered 95% CI of the paired difference above 0, and perfect lineups not lower.
  * Experiment B (shot volume, starters fixed): per-minute use rate (FGA + 0.44 FTA) over the player's last 10 games
    (weights 0.8^k) shrunk to the season rate with 60 minutes of prior, times the Champion's projected minutes, then
    rescaled so each team keeps the Champion's projected team volume (redistribution only, B) or not (B_FREE). FGA,
    FTA, 3PA and PTS scale with the player's use ratio. Success: paired PTS and FGA |error| lower with CI below 0,
    top-30 FGA bias closer to 0, team FGA bias not worse, 80% interval coverage of PTS not below 0.75.
  * Experiment C: A's better variant moves minutes (promoted starter +delta, demoted -delta, delta = the player's own
    pregame starter-minus-bench minutes over the last 15 games, default 8), then B. Same success rule as B plus
    minutes MAE not worse.
Every input of an experiment is information available before tip (logs of earlier dates, the snapshot itself).
Nothing here changes a model, a snapshot or a public projection."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.three_way import Model, _boot, tier, volume_ranks  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
FROM = "2026-11-14"


def _r(x, k=3):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), k)


def main_scenario(sc):
    if not sc:
        return None
    with_p = [s for s in sc if s.get("prob") is not None]
    return max(with_p, key=lambda s: s["prob"]) if with_p else sc[0]


def load():
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    P.row_factory = sqlite3.Row
    logs = defaultdict(list)                 # player -> [(date, gid, team, started, played, min, fga, fta, fg3a, pts)]
    bygame = defaultdict(dict)               # gid -> player -> row
    for r in P.execute("""SELECT game_id, player_id, team_id, game_date_et, started, played, minutes, fga, fta, fg3a, pts, reb, ast
                          FROM player_game_logs WHERE game_date_et >= '2026-10-01' ORDER BY game_date_et"""):
        row = dict(r)
        logs[row["player_id"]].append(row)
        bygame[row["game_id"]][row["player_id"]] = row
    games = [dict(g) for g in P.execute("SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games "
                                        "WHERE game_date_et >= ? ORDER BY tip_utc", (FROM,))]
    return P, logs, bygame, games


def team_games_before(bygame, games_by_team, team, date):
    return [g for g in games_by_team[team] if g["game_date_et"] < date and g["game_id"] in bygame]


def evaluate():
    P, logs, bygame, games = load()
    M = Model(P)
    ranks = volume_ranks(P)
    rdates = sorted(ranks)
    import bisect

    def rank_of(pid, d):
        k = bisect.bisect_right(rdates, d) - 1
        return (ranks.get(d) or (ranks[rdates[k]] if k >= 0 else {})).get(pid)

    games_by_team = defaultdict(list)
    for g in games:
        games_by_team[g["home_team_id"]].append(g)
        games_by_team[g["away_team_id"]].append(g)
    allg = [dict(g) for g in P.execute("SELECT game_id, game_date_et, tip_utc, home_team_id, away_team_id FROM games ORDER BY tip_utc")]
    gbt_all = defaultdict(list)
    for g in allg:
        gbt_all[g["home_team_id"]].append(g)
        gbt_all[g["away_team_id"]].append(g)

    st_rows, pl_rows = [], []
    for g in games:
        gid = g["game_id"]
        box = bygame.get(gid)
        if not box or not any(r["played"] for r in box.values()):
            continue
        sid = M.snapshot_before(gid, g["tip_utc"])
        if not sid:
            continue
        ctx = json.loads(P.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
        pj = M.proj(sid)[0]
        role = {r[0]: r[1] for r in P.execute("SELECT player_id, role_tier FROM minutes_forecasts WHERE snapshot_id=? AND scenario=?",
                                              (sid, M.label(sid)))}
        for side, tid in (("home", g["home_team_id"]), ("away", g["away_team_id"])):
            real = {p for p, r in box.items() if r["team_id"] == tid and r["started"] and r["played"]}
            if len(real) != 5:
                continue                                         # starters not verifiable for this team-game
            sc = main_scenario((ctx.get("scenarios") or {}).get(side))
            if not sc or not sc.get("starters"):
                continue
            champ = set(sc["starters"])
            avail = list((ctx.get("available") or {}).get(side) or [])
            confirmed = bool(((ctx.get("confirmed_starters") or {}).get(side) or []))
            projmin = {p: (pj.get((p, "MIN")) or (0,))[0] or 0 for p in avail}
            prev = [x for x in gbt_all[tid] if x["game_date_et"] < g["game_date_et"] and x["game_id"] in bygame]
            # A1: last game's five, unavailable replaced by projected minutes order
            a1 = set()
            if prev:
                last = bygame[prev[-1]["game_id"]]
                a1 = {p for p, r in last.items() if r["team_id"] == tid and r["started"] and p in avail}
            rest = sorted((p for p in avail if p not in a1), key=lambda p: -projmin.get(p, 0))
            a1 = set((sorted(a1, key=lambda p: -projmin.get(p, 0)) + rest)[:5])
            # A2: recency-weighted start rate over the last 5 team games in which the player was available
            sc2 = {}
            for p in avail:
                ws = 0.0
                wt = 0.0
                k = 0
                for x in reversed(prev):
                    r = bygame[x["game_id"]].get(p)
                    if r is None or not r["played"]:
                        continue
                    w = 0.8 ** k
                    ws += w * (r["started"] or 0)
                    wt += w
                    k += 1
                    if k >= 5:
                        break
                sc2[p] = (ws / wt if wt else 0.0, projmin.get(p, 0))
            a2 = set(sorted(avail, key=lambda p: (-sc2[p][0], -sc2[p][1]))[:5])
            st_rows.append({"gid": gid, "date": g["game_date_et"], "team": tid, "confirmed": confirmed, "real": real,
                            "C": champ, "A1": a1, "A2": a2, "avail": avail})
        # player rows for minutes / volume work
        for pid, r in box.items():
            if (pid, "MIN") not in pj:
                continue
            m = lambda k: (pj.get((pid, k)) or (None,))[0]
            pl_rows.append({"gid": gid, "date": g["game_date_et"], "team": r["team_id"], "pid": pid, "role": role.get(pid),
                            "rank": rank_of(pid, g["game_date_et"]), "played": bool(r["played"]), "started": bool(r["started"]),
                            "proj": {k: m(k) for k in ("MIN", "PTS", "FGA", "FTA", "3PA", "REB", "AST")},
                            "p10": (pj.get((pid, "PTS")) or (None, None))[1], "p90": (pj.get((pid, "PTS")) or (None, None, None))[2],
                            "act": {"MIN": r["minutes"] or 0.0, "PTS": r["pts"], "FGA": r["fga"], "FTA": r["fta"], "3PA": r["fg3a"],
                                    "REB": r["reb"], "AST": r["ast"]}})
    return P, logs, bygame, st_rows, pl_rows, gbt_all


def starters_report(st_rows):
    out = {}
    for v in ("C", "A1", "A2"):
        for subset, rows in (("all", st_rows), ("projected_only", [r for r in st_rows if not r["confirmed"]])):
            n = len(rows)
            if not n:
                continue
            corr = sum(len(r[v] & r["real"]) for r in rows)
            out.setdefault(v, {})[subset] = {"team_games": n, "accuracy": _r(corr / (5 * n), 4), "perfect": sum(r[v] == r["real"] for r in rows)}
    for v in ("A1", "A2"):
        for subset, rows in (("all", st_rows), ("projected_only", [r for r in st_rows if not r["confirmed"]])):
            d = defaultdict(list)
            for r in rows:
                d[r["gid"]].append((len(r[v] & r["real"]) - len(r["C"] & r["real"])) / 5)
            out[v][subset]["diff_vs_champion"] = {"mean": _r(np.mean([x for xs in d.values() for x in xs]), 4), "ci95": _boot(d)}
    # misclassified players (Champion)
    wrong = defaultdict(lambda: {"false_starter": 0, "missed_starter": 0})
    for r in st_rows:
        for p in r["C"] - r["real"]:
            wrong[p]["false_starter"] += 1
        for p in r["real"] - r["C"]:
            wrong[p]["missed_starter"] += 1
    out["champion_most_misclassified"] = sorted(({"player_id": p, **v} for p, v in wrong.items()),
                                                key=lambda x: -(x["false_starter"] + x["missed_starter"]))[:15]
    return out


def minutes_participation(pl_rows):
    """Low-rotation bias with and without conditioning on having played."""
    out = {}
    for role in ("CORE", "ROTATION", "FRINGE", None):
        R = [r for r in pl_rows if r["role"] == role and r["proj"]["MIN"] is not None]
        if not R:
            continue
        played = [r for r in R if r["played"]]
        out[str(role)] = {"n_projected": len(R), "share_played": _r(len(played) / len(R)),
                          "bias_unconditional": _r(np.mean([r["proj"]["MIN"] - r["act"]["MIN"] for r in R]), 2),
                          "bias_if_played": _r(np.mean([r["proj"]["MIN"] - r["act"]["MIN"] for r in played]), 2) if played else None,
                          "mean_proj": _r(np.mean([r["proj"]["MIN"] for r in R]), 2),
                          "mean_actual_incl_dnp": _r(np.mean([r["act"]["MIN"] for r in R]), 2)}
    return out


def fga_causes(pl_rows):
    """Top-30 FGA under-projection split: minutes (projected per-minute rate x real minutes) vs per-minute rate, and the
    team's total volume (projected vs real team FGA)."""
    T1 = [r for r in pl_rows if r["played"] and tier(r["rank"]) == "T1" and None not in (r["proj"]["FGA"], r["act"]["FGA"]) and r["proj"]["MIN"]]
    out = {"n": len(T1)}
    if not T1:
        return out
    bias = np.mean([r["proj"]["FGA"] - r["act"]["FGA"] for r in T1])
    cf = [r["proj"]["FGA"] / r["proj"]["MIN"] * r["act"]["MIN"] for r in T1]          # per-minute rate kept, minutes real
    out["fga_bias"] = _r(bias, 2)
    out["of_which_minutes"] = _r(np.mean([r["proj"]["FGA"] - c for r, c in zip(T1, cf)]), 2)
    out["of_which_rate_per_minute"] = _r(np.mean([c - r["act"]["FGA"] for r, c in zip(T1, cf)]), 2)
    out["min_bias"] = _r(np.mean([r["proj"]["MIN"] - r["act"]["MIN"] for r in T1]), 2)
    out["fga_per36_proj"] = _r(np.mean([36 * r["proj"]["FGA"] / r["proj"]["MIN"] for r in T1]), 2)
    out["fga_per36_real"] = _r(np.mean([36 * r["act"]["FGA"] / max(r["act"]["MIN"], 1) for r in T1]), 2)
    out["started_share"] = _r(np.mean([r["started"] for r in T1]))
    # team volume
    tp, ta = defaultdict(float), defaultdict(float)
    for r in pl_rows:
        if r["proj"]["FGA"] is not None:
            tp[(r["gid"], r["team"])] += r["proj"]["FGA"]
        if r["played"] and r["act"]["FGA"] is not None:
            ta[(r["gid"], r["team"])] += r["act"]["FGA"]
    k = [x for x in tp if x in ta]
    out["team_fga_bias"] = _r(np.mean([tp[x] - ta[x] for x in k]), 2)
    out["team_games"] = len(k)
    return out


def shrunk_use_rate(logs, pid, date, prior_min=60.0, n=10, decay=0.8):
    rows = [r for r in logs.get(pid, []) if r["game_date_et"] < date and r["played"] and r["minutes"] and r["fga"] is not None]
    if not rows:
        return None
    use = lambda r: (r["fga"] or 0) + 0.44 * (r["fta"] or 0)
    season = sum(use(r) for r in rows) / sum(r["minutes"] for r in rows)
    rec = rows[-n:][::-1]
    wu = sum((decay ** k) * use(r) for k, r in enumerate(rec))
    wm = sum((decay ** k) * r["minutes"] for k, r in enumerate(rec))
    return (wu + prior_min * season) / (wm + prior_min)


def starter_delta(logs, pid, date):
    rows = [r for r in logs.get(pid, []) if r["game_date_et"] < date and r["played"]][-15:]
    s = [r["minutes"] for r in rows if r["started"]]
    b = [r["minutes"] for r in rows if not r["started"]]
    return (np.mean(s) - np.mean(b)) if len(s) >= 2 and len(b) >= 2 else 8.0


def experiments(P, logs, st_rows, pl_rows):
    """B, B_FREE and C projections for every played (and projected) player; returns per-variant rows."""
    flips = {}                                                  # (gid, pid) -> +1 promoted / -1 demoted by A2
    for r in st_rows:
        for p in r["A2"] - r["C"]:
            flips[(r["gid"], p)] = 1
        for p in r["C"] - r["A2"]:
            flips[(r["gid"], p)] = -1
    by_team = defaultdict(list)
    for r in pl_rows:
        if None not in (r["proj"]["MIN"], r["proj"]["FGA"], r["proj"]["FTA"], r["proj"]["PTS"]):
            by_team[(r["gid"], r["team"])].append(r)
    for (gid, team), R in by_team.items():
        for variant in ("B", "B_FREE", "C"):
            mins = {}
            for r in R:
                m = r["proj"]["MIN"]
                if variant == "C" and (gid, r["pid"]) in flips:
                    m = max(0.0, m + flips[(gid, r["pid"])] * starter_delta(logs, r["pid"], r["date"]))
                mins[r["pid"]] = m
            if variant == "C":                                  # keep the team's projected minutes total
                tot0, tot1 = sum(r["proj"]["MIN"] for r in R), sum(mins.values())
                if tot1 > 0:
                    mins = {p: v * tot0 / tot1 for p, v in mins.items()}
            use_c = {r["pid"]: r["proj"]["FGA"] + 0.44 * r["proj"]["FTA"] for r in R}
            use_n = {}
            for r in R:
                rate = shrunk_use_rate(logs, r["pid"], r["date"])
                use_n[r["pid"]] = rate * mins[r["pid"]] if rate is not None else use_c[r["pid"]] * (mins[r["pid"]] / r["proj"]["MIN"] if r["proj"]["MIN"] else 1)
            if variant in ("B", "C"):
                s0, s1 = sum(use_c.values()), sum(use_n.values())
                if s1 > 0:
                    use_n = {p: v * s0 / s1 for p, v in use_n.items()}
            for r in R:
                f = use_n[r["pid"]] / use_c[r["pid"]] if use_c[r["pid"]] > 0 else 1.0
                r.setdefault("exp", {})[variant] = {"MIN": mins[r["pid"]], "PTS": r["proj"]["PTS"] * f, "FGA": r["proj"]["FGA"] * f,
                                                     "FTA": r["proj"]["FTA"] * f, "3PA": (r["proj"]["3PA"] or 0) * f,
                                                     "p10": (r["p10"] or 0) * f, "p90": (r["p90"] or 0) * f}


def exp_report(pl_rows):
    out = {}
    R = [r for r in pl_rows if r["played"] and "exp" in r]
    for seg, F in (("ALL", lambda r: True), ("T1", lambda r: tier(r["rank"]) == "T1"), ("STARTERS", lambda r: r["started"]),
                   ("BENCH", lambda r: not r["started"])):
        S = [r for r in R if F(r)]
        if not S:
            continue
        o = {"n": len(S), "games": len({r["gid"] for r in S})}
        for mk in ("MIN", "FGA", "FTA", "3PA", "PTS"):
            rows = [r for r in S if r["act"].get(mk) is not None]
            if not rows:
                continue
            e0 = {r["gid"]: [] for r in rows}
            o[mk] = {"CHAMPION": {"mae": _r(np.mean([abs(r["proj"][mk] - r["act"][mk]) for r in rows if r["proj"][mk] is not None])),
                                  "bias": _r(np.mean([r["proj"][mk] - r["act"][mk] for r in rows if r["proj"][mk] is not None]))}}
            for v in ("B", "B_FREE", "C"):
                d = defaultdict(list)
                for r in rows:
                    if r["proj"][mk] is None:
                        continue
                    d[r["gid"]].append(abs(r["exp"][v][mk] - r["act"][mk]) - abs(r["proj"][mk] - r["act"][mk]))
                o[mk][v] = {"mae": _r(np.mean([abs(r["exp"][v][mk] - r["act"][mk]) for r in rows])),
                            "bias": _r(np.mean([r["exp"][v][mk] - r["act"][mk] for r in rows])),
                            "diff_vs_champion": _r(np.mean([x for xs in d.values() for x in xs]), 4), "ci95": _boot(d)}
        o["pts_cover80"] = {"CHAMPION": _r(np.mean([r["p10"] <= r["act"]["PTS"] <= r["p90"] for r in S if r["p10"] is not None and r["p90"] is not None
                                                     and r["act"]["PTS"] is not None])), **{v: _r(np.mean([r["exp"][v]["p10"] <= r["act"]["PTS"] <= r["exp"][v]["p90"]
                                                                        for r in S if r["p10"] is not None and r["act"]["PTS"] is not None])) for v in ("B", "B_FREE", "C")}}
        out[seg] = o
    # team totals of FGA must stay coherent
    tp = defaultdict(lambda: defaultdict(float))
    ta = defaultdict(float)
    for r in R:
        k = (r["gid"], r["team"])
        tp["CHAMPION"][k] += r["proj"]["FGA"]
        for v in ("B", "B_FREE", "C"):
            tp[v][k] += r["exp"][v]["FGA"]
        ta[k] += r["act"]["FGA"] or 0
    out["team_fga_bias"] = {v: _r(np.mean([tp[v][k] - ta[k] for k in ta]), 2) for v in tp}
    return out


def main(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    P, logs, bygame, st_rows, pl_rows, _ = evaluate()
    experiments(P, logs, st_rows, pl_rows)
    names = dict(P.execute("SELECT player_id, full_name FROM players"))
    sr = starters_report(st_rows)
    for x in sr["champion_most_misclassified"]:
        x["name"] = names.get(x["player_id"], x["player_id"])
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "from": FROM,
           "games": len({r["gid"] for r in pl_rows}), "team_games_starters": len(st_rows),
           "starters": sr, "minutes_participation": minutes_participation(pl_rows), "fga_causes": fga_causes(pl_rows),
           "experiments": exp_report(pl_rows)}
    json.dump(res, open(path, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    print(json.dumps(res, indent=1, default=str)[:9000])


if __name__ == "__main__":
    main(sys.argv[1])
