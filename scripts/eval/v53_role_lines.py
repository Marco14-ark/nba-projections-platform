"""V53 Over/Under by player role on REAL lines and FROZEN pregame snapshots (read-only; aggregates only, no raw prices).

  python scripts/eval/v53_role_lines.py OUT.json            (env NBA_DATA_DIR)

Unit: the line the page shows per (game, player, market) - last pre-tip quote of each (book, line), then the most
balanced prices among books (as web/index.html). Book probability = no-vig Over of that quote.
Each model is scored with ITS OWN last snapshot created at or before the moment the quote was evaluated (and before
tip), through the page's chain (exact Monte Carlo counts -> P(over/under/push) -> BETA_MKT once on half lines).
"Compatible": the model's snapshot knew the same official statuses, available players and confirmed fives as the
Champion's snapshot (info_fp, as scripts/merge_display.py). Models are compared on EXACTLY the same rows:
  SET_3  Champion, V17, V14 all have a compatible snapshot with the full distribution
  SET_4  the same plus V18-B (only games since V18-B's first snapshot, 2026-12-10)
Roles: nba_platform/eval/roles.py (pre-game minutes and usage; never names or lines). "Model favours Over" = page
P(over) > P(under). Nothing here changes a model, a probability or the page."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "research"))
from nba_platform.core.hashing import sha  # noqa: E402
from nba_platform.eval.roles import CATS, key_out, roles_on, usage_rows  # noqa: E402
from nba_platform.results.finals import final_boxes  # noqa: E402
from nba_platform.results.prospective_eval import _db  # noqa: E402
from nba_platform.sim.conditional import given_played  # noqa: E402
from nba_platform.results.three_way import RUN_SLACK_MIN, Model, _actual, _implied, page_probs  # noqa: E402
from v53_role_mc import _ci, _clean, _r, ou_block  # noqa: E402

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
MODELS = {"CHAMPION": "STACK_V2_ENV", "V17": "STACK_V17_BOX_VOLUME", "V14": "STACK_V14_USAGE", "V18B": "STACK_V18B_ROLE"}
LINE_MKTS = ("PTS", "REB", "AST", "3PM", "PRA")
OPP = ("MIN", "FGA", "FTA", "3PA", "AST")


def info_fp(m: Model, sid, cache={}):
    k = (id(m), sid)
    if k not in cache:
        r = m.c.execute("SELECT context FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        try:
            ctx = json.loads(r[0]) if r else {}
        except (TypeError, ValueError):
            ctx = {}
        cache[k] = sha({"st": (ctx.get("info_basis") or ctx).get("statuses"), "av": (ctx.get("info_basis") or ctx).get("available"), "cs": ctx.get("confirmed_starters")}) if r else None
    return cache[k]


def page_lines():
    E = sqlite3.connect(f"file:{os.path.join(D, 'odds', 'pregame_evals.db')}?mode=ro", uri=True)
    last = {}
    for gid, tip, book, pid, mk, side, line, pr, pro, cap, sca in E.execute(
            """SELECT game_id, tip_utc, book, player_id, market, side, line, price, price_other, captured_at, snapshot_created_at
               FROM evals WHERE kind='PLAYER' ORDER BY captured_at"""):
        if mk not in LINE_MKTS or side not in ("over", "under") or pr is None or pro is None or line is None or cap >= tip:
            continue
        po, pu = (pr, pro) if side == "over" else (pro, pr)
        at = max(cap, sca or cap)
        if at >= tip:
            at = cap
        k = (gid, book, pid, mk, line)
        if k in last and last[k]["at"] > at:
            continue
        io, iu = _implied(po), _implied(pu)
        last[k] = {"gid": gid, "tip": tip, "pid": pid, "mk": mk, "line": line, "at": at, "cap": cap, "book_over": io / (io + iu), "gap": abs(io - iu)}
    E.close()
    shown = {}
    for x in last.values():
        k = (x["gid"], x["pid"], x["mk"])
        if k not in shown or x["gap"] < shown[k]["gap"]:
            shown[k] = x
    return list(shown.values())


def main(out):
    p = os.path.join(ROOT, "models", "calibration_beta_mkt.json")
    cal = json.load(open(p)) if os.path.exists(p) else None
    dbs = {k: _db(D, v) for k, v in MODELS.items()}
    M = {k: Model(c) for k, c in dbs.items() if c is not None}
    P = dbs["CHAMPION"]
    logs = pd.read_sql("SELECT game_id, player_id, team_id, game_date_et, played, minutes, fga, fta, tov, not_playing_reason FROM player_game_logs", P)
    U = usage_rows(logs)
    gdate = dict(P.execute("SELECT game_id, game_date_et FROM games"))
    ina = logs[logs.not_playing_reason.fillna("").str.startswith("INACTIVE")].groupby(["game_id", "team_id"])["player_id"].apply(list).to_dict()
    boxes = final_boxes(D)
    role_cache = {}
    rows, integ = [], defaultdict(int)
    why = defaultdict(lambda: defaultdict(int))
    for x in page_lines():
        d = gdate.get(x["gid"])
        b = boxes.get(x["gid"])
        if not d or not b:
            integ["no_final_box"] += 1
            continue
        bp = next(((s, q) for s in ("homeTeam", "awayTeam") for q in b[s]["players"] if f"P{q['personId']}" == x["pid"]), None)
        if bp is None or str(bp[1].get("played")) != "1":
            integ["did_not_play"] += 1
            continue
        st = bp[1].get("statistics") or {}
        act = _actual(st, x["mk"])
        if act is None:
            continue
        if act == x["line"]:
            integ["push"] += 1
            continue
        tid = int(b[bp[0]]["teamId"])
        if d not in role_cache:
            role_cache[d] = roles_on(U, d)
        ro = role_cache[d].get(x["pid"]) or ("SIN_HISTORIA", np.nan, np.nan, 0)
        ko = key_out(role_cache[d], ina.get((x["gid"], tid), []))
        r = {"game_id": x["gid"], "date": d, "player_id": x["pid"], "mk": x["mk"], "line": x["line"], "book": x["book_over"],
             "y": float(act > x["line"]), "act": act, "cat": ro[0], "mpg": ro[1], "usg": ro[2], "key_out": ko[0],
             "act_MIN": _actual(st, "MIN"), "act_FGA": float(st.get("fieldGoalsAttempted") or 0),
             "act_FTA": float(st["freeThrowsAttempted"]) if st.get("freeThrowsAttempted") is not None else np.nan,
             "act_3PA": float(st.get("threePointersAttempted") or 0), "act_AST": float(st.get("assists") or 0)}
        ref = None
        for k, m in M.items():
            if k == "CHAMPION":
                sid = m.snapshot_before(x["gid"], min(x["at"], x["tip"]), inclusive=True)
            else:                                   # shadows freeze a few minutes after the Champion in the same run
                hi = (datetime.fromisoformat(x["at"]) + timedelta(minutes=RUN_SLACK_MIN)).isoformat()
                sid = m.snapshot_before(x["gid"], min(hi, x["tip"]))
            if not sid:
                why[k]["no_snapshot"] += 1
                continue
            fp = info_fp(m, sid)
            if k == "CHAMPION":
                ref = fp
            elif ref is not None and fp != ref:
                why[k]["different_information"] += 1
            dist = m.dist(sid, x["pid"], x["mk"])
            if dist is None:
                why[k]["no_distribution"] += 1
                continue
            pp = page_probs(cal, x["mk"], dist[0], dist[1], x["line"])
            pj = m.proj(sid)[0]
            r[f"{k}_p"] = pp["over"] / max(1e-9, pp["over"] + pp["under"])          # page chain, conditional on no push
            r[f"{k}_raw"] = pp["raw_over"] / max(1e-9, 1 - pp["push"]) if pp["push"] < 1 else np.nan
            r[f"{k}_proj"] = (pj.get((x["pid"], x["mk"])) or (None,))[0]
            for o in OPP:
                r[f"{k}_{o}"] = (pj.get((x["pid"], o)) or (None,))[0]
            r[f"{k}_fp"] = fp
            if k == "V18B":                          # V56: the distribution the page shows, given that he plays (same snapshot)
                q_ = m.c.execute("SELECT p_dnp FROM prop_forecasts WHERE snapshot_id=? AND player_id=? AND scenario=? AND market=?",
                                 (sid, x["pid"], m.label(sid), x["mk"])).fetchone()
                c_ = given_played(dist[0], dist[1], q_[0] if q_ else None)
                g_ = page_probs(cal, x["mk"], dist[0], c_, x["line"])
                r["GP_p"] = g_["over"] / max(1e-9, g_["over"] + g_["under"])
                r["GP_proj"] = float(np.dot(np.arange(len(c_)) + dist[0], c_) / sum(c_))
        if ref is None:
            integ["no_champion_snapshot"] += 1
            continue
        for k in M:
            r[f"{k}_ok"] = f"{k}_p" in r and r.get(f"{k}_fp") == ref and r.get(f"{k}_proj") is not None
        rows.append(r)
    R = pd.DataFrame(rows)
    res = {"rule": __doc__.split("\n\n")[1].strip(), "lines_scored": len(R), "games": int(R.game_id.nunique()) if len(R) else 0,
           "dates": [str(R.date.min()), str(R.date.max())] if len(R) else None, "integrity": dict(integ), "sets": {}}
    if not len(R):
        json.dump(res, open(out, "w"), indent=1)
        return
    for sname, mods in (("SET_CHAMPION", ("CHAMPION",)), ("SET_C_V14", ("CHAMPION", "V14")), ("SET_3", ("CHAMPION", "V17", "V14")),
                        ("SET_4", ("CHAMPION", "V17", "V14", "V18B")), ("SET_V18B", ("CHAMPION", "V14", "V18B"))):
        if not all(f"{k}_ok" in R for k in mods):
            res["sets"][sname] = {"status": "sin datos de algún modelo"}
            continue
        S = R[np.logical_and.reduce([R[f"{k}_ok"] for k in mods])].copy()
        blk = {"lines": int(len(S)), "games": int(S.game_id.nunique()), "models": {}}
        for k in mods:
            mb = {}
            for cat in list(CATS) + ["ALL"]:
                sc = S if cat == "ALL" else S[S.cat == cat]
                cb = {}
                for mk in LINE_MKTS + ("ALL",):
                    q = sc if mk == "ALL" else sc[sc.mk == mk]
                    if len(q) < 10:
                        continue
                    o = ou_block(q.assign(pred=q[f"{k}_proj"]), f"{k}_p", "y", "book", "line", "pred", "act") if mk != "ALL" else \
                        ou_block(q, f"{k}_p", "y", "book")
                    o["raw_pct_model_over"] = _r(100 * np.mean(q[f"{k}_raw"] > .5), 1)
                    cb[mk] = o
                opp = {}
                for o_ in OPP:
                    q = sc[sc.mk == "PTS"].dropna(subset=[f"{k}_{o_}", f"act_{o_}"])
                    if len(q) >= 10:
                        e = q[f"{k}_{o_}"] - q[f"act_{o_}"]
                        opp[o_] = {"n": int(len(q)), "pred": _r(q[f"{k}_{o_}"].mean(), 2), "act": _r(q[f"act_{o_}"].mean(), 2),
                                   "bias": _r(e.mean(), 3), "bias_ci95": _ci(e, q.game_id)}
                cb["opportunities_PTS_rows"] = opp
                ko = sc[(sc.mk == "PTS") & (sc.key_out > 0)]
                if len(ko) >= 10:
                    cb["PTS_con_baja_clave"] = ou_block(ko.assign(pred=ko[f"{k}_proj"]), f"{k}_p", "y", "book", "line", "pred", "act")
                mb[cat] = cb
            blk["models"][k] = mb
        # paired log loss vs Champion and vs V14 on the same rows
        pr = {}
        for a_ in mods:
            for b_ in ("CHAMPION", "V14"):
                if a_ == b_:
                    continue
                for cat in list(CATS) + ["ALL"]:
                    sc = S if cat == "ALL" else S[S.cat == cat]
                    if len(sc) < 20:
                        continue
                    y = sc.y.to_numpy()
                    ll = lambda c: -(y * np.log(np.clip(sc[c], 1e-4, 1 - 1e-4)) + (1 - y) * np.log(1 - np.clip(sc[c], 1e-4, 1 - 1e-4)))  # noqa: E731
                    dd = ll(f"{a_}_p") - ll(f"{b_}_p")
                    pr[f"{a_}-{b_}|{cat}"] = {"n": int(len(sc)), "logloss_diff": _r(dd.mean()), "ci95": _ci(dd, sc.game_id)}
        blk["paired_logloss"] = pr
        res["sets"][sname] = blk
    if "GP_p" in R:
        S, gp = R[R.GP_p.notna() & R.V18B_ok], {}
        LL = lambda q, c: -(q.y * np.log(np.clip(q[c], 1e-4, 1)) + (1 - q.y) * np.log(np.clip(1 - q[c], 1e-4, 1)))  # noqa: E731
        for cat in list(CATS) + ["ALL"]:
            for mk in LINE_MKTS + ("ALL",):
                q = S[((S.cat == cat) | (cat == "ALL")) & ((S.mk == mk) | (mk == "ALL"))]
                if len(q) < 20:
                    continue
                gp[f"{cat}|{mk}"] = {
                    "n": int(len(q)), "games": int(q.game_id.nunique()), "real_over": _r(q.y.mean()), "book_p_over": _r(q.book.mean()),
                    "over_side_pct": {c: _r(100 * (q[f"{c}_p"] > .5).mean(), 1) for c in ("V18B", "GP")},
                    "p_over": {c: _r(q[f"{c}_p"].mean()) for c in ("V18B", "GP")}, "proj_minus_line": {c: _r((q[f"{c}_proj"] - q.line).mean(), 2) for c in ("V18B", "GP")},
                    "proj_minus_actual": {c: _r((q[f"{c}_proj"] - q.act).mean(), 2) for c in ("V18B", "GP")},
                    "logloss": {c: _r(LL(q, k_).mean(), 4) for c, k_ in (("V18B", "V18B_p"), ("GP", "GP_p"), ("book", "book"))},
                    "brier": {c: _r(((q[k_] - q.y) ** 2).mean(), 4) for c, k_ in (("V18B", "V18B_p"), ("GP", "GP_p"), ("book", "book"))},
                    "GP_minus_V18B": [_r((LL(q, "GP_p") - LL(q, "V18B_p")).mean(), 4), _ci(LL(q, "GP_p") - LL(q, "V18B_p"), q.game_id)],
                    "GP_minus_book": [_r((LL(q, "GP_p") - LL(q, "book")).mean(), 4), _ci(LL(q, "GP_p") - LL(q, "book"), q.game_id)]}
        res["v56_given_played"] = gp
    # books by role (all lines with a Champion snapshot, the largest sample)
    bb = {}
    for cat in list(CATS) + ["ALL"]:
        sc = R if cat == "ALL" else R[R.cat == cat]
        for mk in LINE_MKTS:
            q = sc[sc.mk == mk]
            if len(q) >= 10:
                e = q.line - q.act
                bb[f"{cat}|{mk}"] = {"n": int(len(q)), "games": int(q.game_id.nunique()), "book_mean_p_over": _r(q.book.mean()),
                                     "real_over_rate": _r(q.y.mean()), "real_over_ci95": _ci(q.y, q.game_id),
                                     "line_minus_actual": _r(e.mean(), 3), "line_minus_actual_ci95": _ci(e, q.game_id),
                                     "book_brier": _r(np.mean((q.book - q.y) ** 2))}
    res["books_by_role"] = bb
    res["coverage"] = {k: int(R[f"{k}_ok"].sum()) if f"{k}_ok" in R else 0 for k in MODELS}
    res["coverage_missing_reasons"] = {k: dict(v) for k, v in why.items()}
    res["coverage_by_date"] = {k: R[R[f"{k}_ok"]].groupby("date").size().to_dict() for k in MODELS if f"{k}_ok" in R}
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    json.dump(_clean(res), open(out, "w"), indent=1, default=str)
    print(json.dumps(_clean({k: res[k] for k in ("lines_scored", "games", "dates", "integrity", "coverage", "coverage_missing_reasons")}), indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
