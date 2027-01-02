"""V58 prospective tracking of the main model V18-B (read-only; aggregates only, no sportsbook price is written).

  python scripts/eval/v58_tracking.py OUT.json            (env NBA_DATA_DIR)

Only the last snapshot frozen before tip counts, and only if it carries the V58 settings (context.minutes_cfg). Unit: player who
played x market. Projections and distributions are those of the page: given that he plays.
  minutes, PTS, REB, AST, PRA   bias (projection - actual), MAE, and CRPS of the full distribution (not stored for minutes)
  by role                       the same by role from pre-game information (nba_platform/eval/roles.py)
  Champion                      its last snapshot of the same game, on exactly the same rows
  before V58                    V18-B on earlier games (2026-12-11 on): other games, so it is compared through its distance to
                                the Champion on each side (`change_vs_before`), never directly
  real quotes                   last pre-tip two-sided quote of each prop: page P(over) and no-vig book P(over) vs the outcome
Fixed 2026-12-31T22:20Z, before reading any V58 result: nothing is concluded with fewer than MIN_GAMES V58 games (or, for
the calibration, MIN_QUOTES props of MIN_GAMES_Q games). After that a market IMPROVED only if the 95% interval of
`change_vs_before` in CRPS lies below 0, and WORSE if above. Changes no model, promotes nothing.

`separate` (V60, descriptive, no verdict of its own): the three questions apart, each by role, for V58 and for earlier games.
  means           bias and MAE of the projection
  distributions   CRPS, real share inside the 50% / 80% range, width (1 = right; above 1 = too narrow) and centre (0.5 = right)
  over_under      page P(over) and no-vig book P(over) vs the outcome; error of the page median and of the line; `current` keeps
                  only quotes captured at most CURRENT_MIN minutes before tip
  opportunities   bias and MAE of field goal and three-point attempts (free throw attempts have no stored distribution)
  key_absence     bias and MAE of the teammates who played, by the most important regular the snapshot had out
  new_team        minutes, points, PRA, rebounds, assists, FGA and 3PA (FTA has no stored distribution) of players who changed team in season, in games 1-3 and 4-8 with the new one, apart for those who
                  averaged at least MOVED_MIN minutes over their last 10 games before the move, and by whether the five was confirmed.
                  Does not need a Champion projection. Interval by player, from 10 players on (fixed 2027-01-02)"""
import json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts", "eval"), os.path.join(ROOT, "scripts", "research")]
import numpy as np
import pandas as pd
from nba_platform.eval.roles import roles_on, usage_rows
from nba_platform.minutes.engine import MinutesConfig
from nba_platform.results.three_way import Model, page_probs
from nba_platform.sim.conditional import given_played
from nba_platform.sim.rates import RatesConfig
from v56_monitor import COL, _ci, _ll, score

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
CURRENT_MIN, MOVED_MIN = 90, 20.0
SINCE, MIN_GAMES, MIN_GAMES_Q, MIN_QUOTES = "2026-12-11", 150, 100, 1500
MK = ("MIN", "PTS", "REB", "AST", "PRA")
OPP = ("FGA", "3PA")
DIGEST = MinutesConfig(start_floor=True, start_mix=True, start_mix_power=4.0).digest() + ":" + RatesConfig(
    k_use=50.0, hl_use_games=20.0, role_prior=True, role_prior_league="p3", use_gamma=1.062, use_gamma_miss=0.116).digest()


def _open(n):
    return sqlite3.connect(f"file:{os.path.join(D, 'live', n)}?mode=ro", uri=True)


def _sheet(M, sid):
    """{(player, market): (mean, median, lo, counts)} given that he plays; minutes without distribution"""
    lab, out, dnp = M.label(sid), {}, {}
    for pid, m, p in M.c.execute("SELECT player_id, minutes_mean, p_dnp FROM prop_forecasts WHERE snapshot_id=? AND scenario=? AND market='PTS'", (sid, lab)):
        dnp[pid] = p or 0.0
        out[pid, "MIN"] = (m / max(1e-6, 1 - dnp[pid]), None, None)
    for pid, mk, lo, cn in M.c.execute("SELECT player_id, market, lo, counts FROM prop_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab)):
        if mk in COL:
            out[pid, mk] = (None, lo, given_played(lo, json.loads(cn), dnp.get(pid)))
    return out


def rows():
    c, p = _open("shadow_STACK_V18B_ROLE.db"), _open("prospective.db")
    L = pd.read_sql("SELECT game_id, player_id, team_id, game_date_et, played, minutes, fga, fgm, fta, tov, pts, reb, ast, fg3m, fg3a FROM player_game_logs "
                    "WHERE game_date_et >= '2026-07-01'", c)
    G = pd.read_sql("SELECT game_id, game_date_et, tip_utc FROM games WHERE game_date_et >= ? ORDER BY tip_utc", c, params=(SINCE,))
    U, V, C = usage_rows(L), Model(c), Model(p)
    act = {g: x.set_index("player_id") for g, x in L[(L.played == 1) & (L.minutes > 0)].groupby("game_id")}
    role, out, sheets, cover, five = {}, [], {}, defaultdict(int), {}
    for g in G.itertuples():
        sid, cid = V.snapshot_before(g.game_id, g.tip_utc), C.snapshot_before(g.game_id, g.tip_utc)
        if not sid:
            continue
        ctx = json.loads(c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0])
        v58 = ctx.get("minutes_cfg") == DIGEST
        if g.game_id not in act:
            cover["v58_waiting_for_result"] += int(v58 and g.tip_utc < datetime.now(timezone.utc).isoformat())
            continue
        cs = ctx.get("confirmed_starters") or {}
        five[g.game_id] = (bool(v58), sid, {p for k in ("home", "away") for p in cs.get(k) or []}, all(cs.get(k) for k in ("home", "away")))
        if not cid:
            continue
        R = role.setdefault(g.game_date_et, None) or roles_on(U, g.game_date_et)
        role[g.game_date_et] = R
        a, b = _sheet(V, sid), _sheet(C, cid)
        gone = {}
        for s in ("home", "away"):
            out_roles = {R.get(p, ("",))[0] for p in ctx[s]["out"]}
            gone[ctx[s]["team_id"]] = next((k for k in ("ESTRELLA", "TITULAR_SECUNDARIO") if k in out_roles), "NONE")
        sheets[g.game_id] = (bool(v58), a, R)
        for (pid, mk), x in a.items():
            if mk not in MK + OPP or pid not in act[g.game_id].index or (pid, mk) not in b:
                continue
            r = act[g.game_id].loc[pid]
            y, q = float(r.minutes if mk == "MIN" else sum(r[k] for k in COL[mk])), []
            for m, lo, cn in (x, b[pid, mk]):
                q += [m, np.nan] if mk == "MIN" else [score(lo, cn, y)[0], score(lo, cn, y)[2]]
            d = score(x[1], x[2], y)[3:] if mk != "MIN" else (np.nan,) * 4
            out.append((g.game_id, bool(v58), R.get(pid, ("SIN_HISTORIA",))[0], mk, y, *q, *map(float, d), gone.get(int(r.team_id), "NONE")))
    return pd.DataFrame(out, columns=["g", "v58", "role", "mk", "y", "m", "crps", "m_ch", "crps_ch", "pit", "pit2", "in50", "in80", "gone"]), sheets, act, dict(cover), new_team_rows(V, L, five)


def moves(L):
    """{(game, player): (games already played with the new team, mean minutes of the last 10 games before the move)}, first 8 games;
    regular season of one year, games played only"""
    out = {}
    for pid, h in L[(L.played == 1) & (L.minutes > 0) & L.game_id.str.startswith("002")].sort_values(["game_date_et", "game_id"]).groupby("player_id"):
        t, m, g = h.team_id.tolist(), h.minutes.tolist(), h.game_id.tolist()
        for i in (i for i in range(1, len(t)) if t[i] != t[i - 1]):
            for k in range(min(8, len(t) - i)):
                if t[i + k] != t[i]:
                    break
                out[g[i + k], pid] = (k, float(np.mean(m[max(0, i - 10):i])))
    return out


def new_team_rows(V, L, five):
    real, out, memo = L.set_index(["game_id", "player_id"]), [], {}
    for (g, pid), (k, before) in moves(L).items():
        if g not in five:
            continue
        v58, sid, st, both = five[g]
        a = memo.setdefault(sid, None) or _sheet(V, sid)
        memo[sid] = a
        r = real.loc[(g, pid)]
        lineup = "CONFIRMED_STARTER" if pid in st else "CONFIRMED_BENCH" if both else "NOT_CONFIRMED"
        grp = ("REGULAR" if before >= MOVED_MIN else "OTHER") + ("_GAMES_1_3" if k < 3 else "_GAMES_4_8")
        for mk in MK + OPP:
            x = a.get((pid, mk))
            y = float(r.minutes if mk == "MIN" else sum(r[k] for k in COL[mk]))
            m = np.nan if x is None else x[0] if mk == "MIN" else score(x[1], x[2], y)[0]
            out.append((g, pid, v58, grp, lineup, mk, y, m))
    return pd.DataFrame(out, columns=["g", "pid", "v58", "grp", "lineup", "mk", "y", "m"])


def new_team(q):
    f = lambda x: round(float(x), 4)  # noqa: E731

    def b(z):
        w = z[z.m.notna()]
        r = {"n": int(len(w)), "players": int(w.pid.nunique()), "not_projected": int(len(z) - len(w))}
        if len(w):
            r.update({"projected": f(w.m.mean()), "real": f(w.y.mean()), "bias": f((w.m - w.y).mean()), "mae": f((w.m - w.y).abs().mean())})
        return r | ({"bias_ci95": _ci(w.m - w.y, w.pid)} if r["players"] >= 10 else {})
    return {k: {m: {"ALL": b(z), **{s: b(y) for s, y in z.groupby("lineup")}} for m, z in w.groupby("mk")} for k, w in q.groupby("grp")}


def block(q):
    r = {"n": int(len(q)), "games": int(q.g.nunique())}
    if not len(q):
        return r
    f = lambda x: None if pd.isna(x) else round(float(x), 4)
    r.update({"bias": f((q.m - q.y).mean()), "mae": f((q.m - q.y).abs().mean()), "crps": f(q.crps.mean()),
              "champion": {"bias": f((q.m_ch - q.y).mean()), "mae": f((q.m_ch - q.y).abs().mean()), "crps": f(q.crps_ch.mean())}})
    if r["games"] >= 10:
        r["bias_ci95"] = _ci(q.m - q.y, q.g)
        d = (q.m - q.y).abs() - (q.m_ch - q.y).abs() if q.crps.isna().all() else q.crps - q.crps_ch
        r["vs_champion"], r["vs_champion_ci95"] = f(d.mean()), _ci(d, q.g)
    return r


def change(new, old, B=2000):
    """(V18-B minus Champion) on V58 games less the same distance on earlier games; CRPS (MAE for minutes); bootstrap by game"""
    def per(q):
        d = (q.m - q.y).abs() - (q.m_ch - q.y).abs() if q.crps.isna().all() else q.crps - q.crps_ch
        return pd.DataFrame({"d": d, "g": q.g}).groupby("g").d.agg(["sum", "size"]).to_numpy(float)
    a, b, rng = per(new), per(old), np.random.default_rng(58)
    if len(a) < 10 or len(b) < 10:
        return None
    bs = lambda x: (lambda i: x[i, 0].sum(1) / x[i, 1].sum(1))(rng.integers(0, len(x), (B, len(x))))
    d = bs(a) - bs(b)
    return {"value": round(float(a[:, 0].sum() / a[:, 1].sum() - b[:, 0].sum() / b[:, 1].sum()), 4), "ci95": [round(float(v), 4) for v in np.percentile(d, [2.5, 97.5])]}


def verdict(ch, games):
    if games < MIN_GAMES or not ch:
        return "INSUFFICIENT_DATA"
    return "IMPROVED" if ch["ci95"][1] < 0 else "WORSE" if ch["ci95"][0] > 0 else "NOT_SHOWN"


def quote_rows(sheets, act, cal):
    if not sheets or not os.path.exists(os.path.join(D, "odds", "pregame_evals.db")):
        return pd.DataFrame(columns=["g", "mk", "p", "book", "y", "v58", "role", "med", "line", "act", "lead"])
    from v53_role_lines import page_lines
    R = []
    for x in page_lines():
        v58, s, role = sheets.get(x["gid"]) or (None, None, None)
        a = act.get(x["gid"])
        if s is None or x["pid"] not in a.index or (x["pid"], x["mk"]) not in s or x["mk"] not in COL:
            continue
        y = float(sum(a.loc[x["pid"]][k] for k in COL[x["mk"]]))
        if y == x["line"]:
            continue
        _, lo, cn = s[x["pid"], x["mk"]]
        p = page_probs(cal, x["mk"], lo, cn, x["line"])
        R.append((x["gid"], x["mk"], p["over"] / max(1e-9, p["over"] + p["under"]), x["book_over"], float(y > x["line"]), v58, role.get(x["pid"], ("SIN_HISTORIA",))[0], score(lo, cn, y)[1],
                  x["line"], y, (datetime.fromisoformat(x["tip"]) - datetime.fromisoformat(x["cap"])).total_seconds() / 60))
    return pd.DataFrame(R, columns=["g", "mk", "p", "book", "y", "v58", "role", "med", "line", "act", "lead"])


def q_block(z):
    r = {"n": int(len(z)), "games": int(z.g.nunique())}
    if len(z):
        r.update({"p_over": round(float(z.p.mean()), 4), "book_over": round(float(z.book.mean()), 4), "real_over": round(float(z.y.mean()), 4),
                  "brier": round(float(((z.p - z.y) ** 2).mean()), 4), "brier_book": round(float(((z.book - z.y) ** 2).mean()), 4),
                  "logloss": round(float(_ll(z.p, z.y).mean()), 4), "logloss_book": round(float(_ll(z.book, z.y).mean()), 4),
                  "bands": [{"band": str(k), "n": int(len(w)), "pred": round(float(w.p.mean()), 3), "real": round(float(w.y.mean()), 3)}
                            for k, w in z.groupby(pd.cut(z.p, [0, .35, .45, .55, .65, 1.0]), observed=True)]})
        if r["games"] >= 10:
            r["logloss_minus_book_ci95"] = _ci(_ll(z.p, z.y) - _ll(z.book, z.y), z.g)
    return r


def quotes(q):
    b = q_block
    out = {**b(q), "by_market": {m: b(z) for m, z in q.groupby("mk")}}
    out["status"] = "REPORTABLE" if out["n"] >= MIN_QUOTES and out["games"] >= MIN_GAMES_Q else "INSUFFICIENT_DATA"
    return out


def separate(q, o):
    """means / distributions / over-under apart, by role; q = projection rows, o = quote rows of one period"""
    f = lambda x: None if pd.isna(x) else round(float(x), 4)  # noqa: E731

    def means(z):
        return {"n": int(len(z)), "games": int(z.g.nunique()), "bias": f((z.m - z.y).mean()), "mae": f((z.m - z.y).abs().mean()),
                **({"bias_ci95": _ci(z.m - z.y, z.g)} if z.g.nunique() >= 10 else {})}

    def dist(z):
        return {"n": int(len(z)), "games": int(z.g.nunique()), "crps": f(z.crps.mean()), "in50": f(z.in50.mean()), "in80": f(z.in80.mean()),
                "width": f(12 * (z.pit2 - z.pit + .25).mean()), "centre": f(z.pit.mean())}

    def ou(z):
        r = {k: v for k, v in q_block(z).items() if k != "bands"}
        if len(z):
            r.update({"mae_median": f((z.med - z.act).abs().mean()), "mae_line": f((z.line - z.act).abs().mean())})
        return r
    opp, q = q[q.mk.isin(OPP)], q[~q.mk.isin(OPP)]
    pick = pd.concat([q[q.mk.isin(("MIN", "PTS"))], opp[opp.mk == "FGA"]])
    out = {"means": {}, "distributions": {}, "over_under": {}, "opportunities": {},
           "key_absence": {k: {"ALL": {m: means(z) for m, z in w.groupby("mk")}, **{r: {m: means(z) for m, z in y.groupby("mk")} for r, y in w.groupby("role")}}
                           for k, w in pick.groupby("gone")}}
    for r in ["ALL", *sorted(q.role.unique())]:
        a, b = (q, o) if r == "ALL" else (q[q.role == r], o[o.role == r])
        out["means"][r] = {m: means(z) for m, z in a.groupby("mk")}
        out["opportunities"][r] = {m: means(z) for m, z in (opp if r == "ALL" else opp[opp.role == r]).groupby("mk")}
        out["distributions"][r] = {m: dist(z) for m, z in a[a.mk != "MIN"].groupby("mk")}
        out["over_under"][r] = {"all": ou(b), "current": ou(b[b.lead <= CURRENT_MIN])}
    return out


def main(out):
    cal = json.load(open(os.path.join(ROOT, "models", "calibration_beta_mkt.json")))
    q, sheets, act, cover, moved = rows()
    new, old = q[q.v58], q[~q.v58]
    n = int(new.g.nunique())
    o = quote_rows(sheets, act, cal)
    mk = {}
    for m in MK:
        a, b = new[new.mk == m], old[old.mk == m]
        ch = change(a, b)
        mk[m] = {"v58": block(a), "before_v58": block(b), "change_vs_before": ch, "verdict": verdict(ch, n)}
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": "V18B", "settings": DIGEST, "rule": __doc__.split("\n\n", 2)[2].strip(),
           "games_v58": n, "games_needed": MIN_GAMES, **cover, "status": "REPORTABLE" if n >= MIN_GAMES else "INSUFFICIENT_DATA", "markets": mk,
           "by_role": {f"{r}|{m}": block(z) for (r, m), z in new[new.mk.isin(MK)].groupby(["role", "mk"])}, "real_quotes": quotes(o[o.v58 == True]),  # noqa: E712
           "separate": {"v58": separate(new, o[o.v58 == True]), "before_v58": separate(old, o[o.v58 == False])},
           "new_team": {"v58": new_team(moved[moved.v58 == True]), "before_v58": new_team(moved[moved.v58 == False])}}
    json.dump(res, open(out, "w"), indent=1)
    print(json.dumps({k: res[k] for k in ("status", "games_v58", "games_needed")} | cover | {"quotes": res["real_quotes"]["n"]}
                     | {m: {s: {k: x[s].get(k) for k in ("n", "bias", "mae", "crps")} for s in ("v58", "before_v58")} for m, x in mk.items()}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
