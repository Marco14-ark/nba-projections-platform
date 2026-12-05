"""V44 component-by-component value of the verified box scores the Champion's rates leave out (read-only; 'v44_comp').

Since 2026-11-28 the Champion's opportunity rates, team pace / efficiency and league environment drop every game without
official play-by-play; the verified Highlightly boxes (official five checked 40/40) carry every BOX count but no shot
location, FT trips or on-court context. Question: for each component, does adding those games predict the NEXT game
better? Each component is tested separately; nothing is combined into a model here.

Method (transparent proxy, not the Champion's code): for every target game dated >= 2026-11-28, two histories of the
same player / team, both strictly before the target date:
  STALE = only games up to 2026-11-27 (what the Champion's rates can use)
  FRESH = every verified game before the target date (official + verified box)
Same estimator for both: exponentially weighted (players half-life 15 games, teams 10), shrunk to the league
(per-36 rates: 300 minutes; percentages: 100 attempts; team ratios: 5 games). Possessions use the box estimator
FGA + 0.44 FTA - OREB + TOV for BOTH histories, so the comparison isolates recency, not the estimator.
Targets: the real per-36 rate / percentage in the target game (players with >= 10 minutes; percentages weighted by
attempts), and the team's possessions per 48 and points per possession.
Prop effect: predicted count = rate x the Champion's FROZEN projected minutes for that game (pregame) / 36, vs the real
count (PTS, REB, AST, FGA, 3PA, FTA, 3PM). Market effect: predicted team points = mean pace of both teams x team points
per possession (game minutes), and the game total; compared with each other and with the Champion's frozen total.
All differences are paired and bootstrapped by NBA game.

Component classes (what the box can and cannot give):
  EXACT from box     minutes, FGA, 3PA, 3PM, FTA, FTM, TOV, OREB, DREB, AST, points; 3P%, FT%, overall 2P%; team totals
  ESTIMATED          possessions (box formula; V27: 1.29 mean error vs play-by-play), on-court possessions (minutes
                     share), on-court misses and teammate makes (minutes share), FT trips (FTA x own trips per FTA)
  PLAY-BY-PLAY ONLY  rim vs mid-range split of 2PA and their percentages; true on-court lineups"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.three_way import Model, _boot  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
CUT = "2026-11-27"
NOW = datetime.now(timezone.utc)
P36 = {"FGA": "fga", "3PA": "fg3a", "FTA": "fta", "TOV": "tov", "OREB": "oreb", "DREB": "dreb", "AST": "ast", "PTS": "pts", "3PM": "fg3m"}
PCT = {"3P%": ("fg3m", "fg3a"), "FT%": ("ftm", "fta"), "2P%": ("fg2m", "fg2a")}


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def ew(vals, wts, hl):
    n = len(vals)
    if not n:
        return None, 0.0
    w = np.power(0.5, np.arange(n)[::-1] / hl) * np.asarray(wts, float)
    return float(np.sum(w * np.asarray(vals, float)) / max(np.sum(w), 1e-9)), float(np.sum(w))


def main(path):
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    cols = [r[1] for r in P.execute("PRAGMA table_info(player_game_logs)")]
    src = "source" if "source" in cols else "NULL"
    rows = [dict(zip(("gid", "pid", "tid", "date", "played", "min", "pts", "fga", "fgm", "fg3a", "fg3m", "fta", "ftm", "oreb", "dreb", "ast", "tov", "src"), r))
            for r in P.execute(f"SELECT game_id, player_id, team_id, game_date_et, played, minutes, pts, fga, fgm, fg3a, fg3m, fta, ftm, oreb, dreb, ast, tov, {src} "
                               "FROM player_game_logs WHERE game_date_et >= '2026-10-01' ORDER BY game_date_et")]
    need = ("pts", "fga", "fgm", "fg3a", "fg3m", "fta", "ftm", "oreb", "dreb", "ast", "tov")
    played = [r for r in rows if r["played"] and (r["min"] or 0) > 0 and all(r[k] is not None for k in need)]
    for r in played:
        r["fg2a"], r["fg2m"] = r["fga"] - r["fg3a"], r["fgm"] - r["fg3m"]
    # team-game box totals
    tg = defaultdict(lambda: defaultdict(float))
    for r in played:
        t = tg[(r["gid"], r["tid"])]
        for k in need + ("min",):
            t[k] += r[k] or 0
        t["date"] = r["date"]
    games = defaultdict(list)
    for (gid, tid), t in tg.items():
        games[gid].append((tid, t))
    team_hist = defaultdict(list)                     # tid -> [(date, gid, poss48, ppp)]
    for gid, tt in games.items():
        if len(tt) != 2:
            continue
        poss = np.mean([t["fga"] + 0.44 * t["fta"] - t["oreb"] + t["tov"] for _, t in tt])
        gmin = np.mean([t["min"] for _, t in tt]) / 5
        if poss <= 0 or gmin <= 0:
            continue
        for tid, t in tt:
            team_hist[tid].append((t["date"], gid, poss * 48 / gmin, t["pts"] / poss))
    for t in team_hist:
        team_hist[t].sort()
    ph = defaultdict(list)
    for r in played:
        ph[r["pid"]].append(r)
    # league means (stale period) for shrinkage
    st = [r for r in played if r["date"] <= CUT]
    L36 = {k: 36 * sum(r[c] for r in st) / sum(r["min"] for r in st) for k, c in P36.items()}
    LP = {k: sum(r[a] for r in st) / max(1, sum(r[b] for r in st)) for k, (a, b) in PCT.items()}
    M = Model(P)
    tips = dict(P.execute("SELECT game_id, tip_utc FROM games"))
    hom = dict(P.execute("SELECT game_id, home_team_id FROM games"))
    targets = sorted({r["gid"] for r in played if r["date"] > CUT})
    res_p36 = {k: {"stale": defaultdict(list), "fresh": defaultdict(list)} for k in P36}
    res_pct = {k: {"stale": defaultdict(list), "fresh": defaultdict(list)} for k in PCT}
    props = {k: defaultdict(list) for k in ("PTS", "REB", "AST", "FGA", "3PA", "FTA", "3PM")}
    props_abs = {k: {"stale": [], "fresh": [], "champion": []} for k in props}
    team_res = {"pace48": defaultdict(list), "ppp": defaultdict(list)}
    team_bias = {"pace48": {"stale": [], "fresh": []}, "ppp": {"stale": [], "fresh": []}}
    tot = {"stale": [], "fresh": [], "champion": [], "gid": []}
    n_fresh_games = defaultdict(int)
    for gid in targets:
        trs = [r for r in played if r["gid"] == gid]
        d = trs[0]["date"]
        sid = M.snapshot_before(gid, tips.get(gid, "9")) if tips.get(gid) else None
        proj = M.proj(sid)[0] if sid else {}
        for r in trs:
            h_all = [x for x in ph[r["pid"]] if x["date"] < d]
            hs = {"stale": [x for x in h_all if x["date"] <= CUT], "fresh": h_all}
            if len(hs["stale"]) < 3:
                continue
            n_fresh_games[len(h_all) - len(hs["stale"])] += 1
            est = {}
            for v, h in hs.items():
                e = {}
                for k, c in P36.items():
                    m, wsum = ew([36 * x[c] / x["min"] for x in h], [x["min"] for x in h], 15)
                    mins = sum(x["min"] for x in h[-30:])
                    e[k] = (m * min(mins, 900) + L36[k] * 300) / (min(mins, 900) + 300)
                for k, (a, b) in PCT.items():
                    att = sum(x[b] for x in h[-30:])
                    mk = sum(x[a] for x in h[-30:])
                    e[k] = (mk + 100 * LP[k]) / (att + 100)
                est[v] = e
            if r["min"] >= 10:
                for k, c in P36.items():
                    y = 36 * r[c] / r["min"]
                    for v in ("stale", "fresh"):
                        res_p36[k][v][gid].append((abs(est[v][k] - y), r["min"]))
                for k, (a, b) in PCT.items():
                    if r[b] > 0:
                        y = r[a] / r[b]
                        for v in ("stale", "fresh"):
                            res_pct[k][v][gid].append((abs(est[v][k] - y), r[b]))
            pm = (proj.get((r["pid"], "MIN")) or (None,))[0]
            if pm is None:
                continue
            for k, parts in (("PTS", ("PTS",)), ("REB", ("OREB", "DREB")), ("AST", ("AST",)), ("FGA", ("FGA",)), ("3PA", ("3PA",)),
                             ("FTA", ("FTA",)), ("3PM", ("3PM",))):
                y = sum(r[P36[p]] for p in parts)
                a_ = sum(est["stale"][p] for p in parts) * pm / 36
                b_ = sum(est["fresh"][p] for p in parts) * pm / 36
                props[k][gid].append(abs(b_ - y) - abs(a_ - y))
                props_abs[k]["stale"].append(a_ - y); props_abs[k]["fresh"].append(b_ - y)
                ch = (proj.get((r["pid"], k)) or (None,))[0]
                if ch is not None:
                    props_abs[k]["champion"].append(ch - y)
        # teams
        tt = games.get(gid) or []
        if len(tt) == 2:
            pred = {}
            for tid, t in tt:
                h_all = [x for x in team_hist[tid] if x[0] < d]
                for v, h in (("stale", [x for x in h_all if x[0] <= CUT]), ("fresh", h_all)):
                    if len(h) < 3:
                        continue
                    pace, _ = ew([x[2] for x in h], [1] * len(h), 10)
                    ppp, _ = ew([x[3] for x in h], [1] * len(h), 10)
                    lg_pace = np.mean([x[2] for x in h]); lg_ppp = np.mean([x[3] for x in h])
                    pred[(tid, v)] = ((pace * len(h) + lg_pace * 5) / (len(h) + 5), (ppp * len(h) + lg_ppp * 5) / (len(h) + 5))
            real = {tid: next(x for x in team_hist[tid] if x[1] == gid) for tid, _ in tt if any(x[1] == gid for x in team_hist[tid])}
            if len(real) == 2 and all((tid, v) in pred for tid, _ in tt for v in ("stale", "fresh")):
                for tid, _ in tt:
                    for k, i in (("pace48", 0), ("ppp", 1)):
                        ys = real[tid][2 + i]
                        team_res[k][gid].append(abs(pred[(tid, "fresh")][i] - ys) - abs(pred[(tid, "stale")][i] - ys))
                        team_bias[k]["stale"].append(pred[(tid, "stale")][i] - ys); team_bias[k]["fresh"].append(pred[(tid, "fresh")][i] - ys)
                gmin = np.mean([t["min"] for _, t in tt]) / 5
                y_tot = sum(t["pts"] for _, t in tt)
                for v in ("stale", "fresh"):
                    pace = np.mean([pred[(tid, v)][0] for tid, _ in tt]) * gmin / 48
                    tot[v].append(sum(pace * pred[(tid, v)][1] for tid, _ in tt) - y_tot)
                ch = None
                if sid:
                    pl = json.loads((P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (sid,)).fetchone() or ["{}"])[0])
                    blk = ((pl.get(M.label(sid)) or (next(iter(pl.values())) if pl else {})) or {}).get("markets") or {}
                    ch = (blk.get("total") or {}).get("mean")
                tot["champion"].append((ch - y_tot) if ch is not None else np.nan)
                tot["gid"].append(gid)

    def wmae(dd):
        a = [x for v in dd.values() for x in v]
        return _r(sum(e * w for e, w in a) / max(1e-9, sum(w for _, w in a))) if a else None

    def paired_w(st_, fr_):
        diff = {g: [sum((f[0] - s[0]) * s[1] for s, f in zip(st_[g], fr_[g])) / max(1e-9, sum(s[1] for s in st_[g]))] for g in st_ if st_[g]}
        return {"diff": _r(np.mean([v[0] for v in diff.values()])) if diff else None, "ci95": _boot(diff)}
    out = {"generated_at": NOW.isoformat(timespec="seconds"), "rule": __doc__, "target_games": len(targets),
           "fresh_games_added_per_player_target": dict(sorted(n_fresh_games.items())),
           "player_rates_per36": {k: {"stale_wmae": wmae(v["stale"]), "fresh_wmae": wmae(v["fresh"]), "diff_ci95": paired_w(v["stale"], v["fresh"])} for k, v in res_p36.items()},
           "player_percentages": {k: {"stale_wmae": wmae(v["stale"]), "fresh_wmae": wmae(v["fresh"]), "diff_ci95": paired_w(v["stale"], v["fresh"])} for k, v in res_pct.items()},
           "props_with_champion_minutes": {k: {"n": len(props_abs[k]["stale"]), "stale_mae": _r(np.mean(np.abs(props_abs[k]["stale"])), 3),
                                               "fresh_mae": _r(np.mean(np.abs(props_abs[k]["fresh"])), 3),
                                               "diff": _r(np.mean([x for v in props[k].values() for x in v]), 4), "diff_ci95": _boot(props[k]),
                                               "stale_bias": _r(np.mean(props_abs[k]["stale"]), 3), "fresh_bias": _r(np.mean(props_abs[k]["fresh"]), 3),
                                               "champion_mae_same_rows": _r(np.mean(np.abs(props_abs[k]["champion"])), 3) if props_abs[k]["champion"] else None,
                                               "champion_bias": _r(np.mean(props_abs[k]["champion"]), 3) if props_abs[k]["champion"] else None}
                                           for k in props},
           "teams": {k: {"stale_bias": _r(np.mean(team_bias[k]["stale"]), 4), "fresh_bias": _r(np.mean(team_bias[k]["fresh"]), 4),
                         "mae_diff": _r(np.mean([x for v in team_res[k].values() for x in v]), 4), "diff_ci95": _boot(team_res[k]),
                         "n_team_games": len(team_bias[k]["stale"])} for k in team_res},
           "game_total": {"n": len(tot["stale"]), "stale_mae": _r(np.mean(np.abs(tot["stale"])), 2), "stale_bias": _r(np.mean(tot["stale"]), 2),
                          "fresh_mae": _r(np.mean(np.abs(tot["fresh"])), 2), "fresh_bias": _r(np.mean(tot["fresh"]), 2),
                          "champion_mae": _r(np.nanmean(np.abs(tot["champion"])), 2), "champion_bias": _r(np.nanmean(tot["champion"]), 2),
                          "fresh_minus_stale_ci95": _boot({g: [abs(b) - abs(a)] for g, a, b in zip(tot["gid"], tot["stale"], tot["fresh"])})},
           "league_ppp": {"through_cut": _r(np.mean([x[3] for h in team_hist.values() for x in h if x[0] <= CUT]), 4),
                          "after_cut": _r(np.mean([x[3] for h in team_hist.values() for x in h if x[0] > CUT]), 4),
                          "last_15_days_before_cut": _r(np.mean([x[3] for h in team_hist.values() for x in h if "2026-11-12" < x[0] <= CUT]), 4)},
           "league_pace48": {"through_cut": _r(np.mean([x[2] for h in team_hist.values() for x in h if x[0] <= CUT]), 3),
                             "after_cut": _r(np.mean([x[2] for h in team_hist.values() for x in h if x[0] > CUT]), 3)}}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(out, open(path, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in out.items() if k != "rule"}, indent=1, default=str)[:9000])


if __name__ == "__main__":
    main(sys.argv[1])
