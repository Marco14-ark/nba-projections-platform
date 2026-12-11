"""V53 prospective test of C2 ROLE_PLATT (non-star) on STACK_V18B_ROLE, the main experimental model. Read-only;
aggregates only (no raw prices). Nothing here changes a probability the page shows.

Pre-registered (2026-12-11, owner's approval; parameters frozen in models/c2_role_platt_v18b.json, fitted only on the
V53 walk-forward through 2026-12-10, before any game of the sample):
  calibrator  P_c2 = 1 / (1 + exp(-(a + b * logit(clip(P_raw, 0.001, 0.999))))) per (role category, market), applied to
              the RAW Monte Carlo P(over | no push) of V18-B's own last pregame snapshot. Stars (ESTRELLA) are never
              recalibrated; players without history (SIN_HISTORIA) are excluded.
  reference   P_page: the probability the page shows for the same V18-B snapshot (exact counts -> BETA_MKT once on half
              lines).
  sample      NBA games dated 2026-12-12 or later whose tip has passed and whose final box is known; the line the page
              shows (last pre-tip quote per book and line, then the most balanced prices among books); player played,
              no push; role from nba_platform/eval/roles.py (pre-game only): TITULAR_SECUNDARIO, ROL, SUPLENTE;
              markets PTS, REB, AST, 3PM, PRA.
  success     with >= 30 games AND >= 300 lines:
                pooled log loss difference (P_c2 - P_page): game-clustered 95% CI upper bound < 0, AND
                pooled Brier difference: point estimate < 0, AND
                each category with >= 50 lines and each market with >= 100 lines: log loss CI upper bound <= +0.005.
              Fewer -> PENDING. A MEETS_CRITERIA result is NOT applied automatically (it needs the owner's approval).
  python scripts/eval/v53_c2_compare.py OUT.json"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))
sys.path.insert(0, os.path.join(ROOT, "scripts", "research"))

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
SHADOW = "STACK_V18B_ROLE"
FROM_DATE = "2026-12-12"
MIN_GAMES, MIN_LINES = 30, 300
CAT_MIN, MKT_MIN, GUARD = 50, 100, 0.005
CATS = ("TITULAR_SECUNDARIO", "ROL", "SUPLENTE")
MKTS = ("PTS", "REB", "AST", "3PM", "PRA")
PARAMS = os.path.join(ROOT, "models", "c2_role_platt_v18b.json")


def apply_c2(params: dict, cat: str, mk: str, p_raw: float) -> float | None:
    """Frozen C2 for one line; None for stars / unknown categories (never recalibrated)."""
    k = params.get(f"{cat}|{mk}")
    if k is None or p_raw is None or not np.isfinite(p_raw):
        return None
    p = min(max(p_raw, 1e-3), 1 - 1e-3)
    return float(1 / (1 + np.exp(-(k["a"] + k["b"] * np.log(p / (1 - p))))))


def _ll(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def compare(D=D):
    from v53_role_mc import _ci, _clean, _r, reliab
    base = {"shadow": SHADOW, "from": FROM_DATE, "rule": __doc__.split("\n\n")[1].strip(), "games_needed": MIN_GAMES,
            "lines_needed": MIN_LINES}
    sdb = os.path.join(D, "live", f"shadow_{SHADOW}.db")
    pdb = os.path.join(D, "live", "prospective.db")
    edb = os.path.join(D, "odds", "pregame_evals.db")
    if not all(os.path.exists(p) for p in (sdb, pdb, edb)) or not os.path.exists(PARAMS):
        return {**base, "status": "PENDING", "reason": "faltan bases de datos o parámetros en este entorno", "games": 0, "lines": 0}
    import v53_role_lines as RL
    from nba_platform.eval.roles import roles_on, usage_rows
    from nba_platform.results.finals import final_boxes
    from nba_platform.results.three_way import Model, _actual, page_probs
    RL.D = D
    params = json.load(open(PARAMS))["params"]
    cal_p = os.path.join(ROOT, "models", "calibration_beta_mkt.json")
    cal = json.load(open(cal_p)) if os.path.exists(cal_p) else None
    S = Model(sqlite3.connect(f"file:{sdb}?mode=ro", uri=True))
    P = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True)
    logs = pd.read_sql("SELECT game_id, player_id, team_id, game_date_et, played, minutes, fga, fta, tov FROM player_game_logs", P)
    U = usage_rows(logs)
    gdate = dict(P.execute("SELECT game_id, game_date_et FROM games"))
    boxes = final_boxes(D)
    now = datetime.now(timezone.utc).isoformat()
    roles, rows = {}, []
    for x in RL.page_lines():
        d = gdate.get(x["gid"])
        if not d or d < FROM_DATE or x["tip"] >= now or x["gid"] not in boxes:
            continue
        b = boxes[x["gid"]]
        bp = next((q for s in ("homeTeam", "awayTeam") for q in b[s]["players"] if f"P{q['personId']}" == x["pid"]), None)
        if bp is None or str(bp.get("played")) != "1":
            continue
        act = _actual(bp.get("statistics") or {}, x["mk"])
        if act is None or act == x["line"]:
            continue
        if d not in roles:
            roles[d] = roles_on(U, d)
        cat = (roles[d].get(x["pid"]) or ("SIN_HISTORIA",))[0]
        if cat not in CATS:
            continue
        sid = S.snapshot_before(x["gid"], min(x["at"], x["tip"]), inclusive=True)
        dist = S.dist(sid, x["pid"], x["mk"]) if sid else None
        if dist is None:
            continue
        pp = page_probs(cal, x["mk"], dist[0], dist[1], x["line"])
        if pp["push"] >= 1:
            continue
        raw = pp["raw_over"] / (1 - pp["push"])
        rows.append({"game_id": x["gid"], "cat": cat, "mk": x["mk"], "y": float(act > x["line"]), "book": x["book_over"],
                     "p_page": pp["over"] / max(1e-9, pp["over"] + pp["under"]), "p_raw": raw,
                     "p_c2": apply_c2(params, cat, x["mk"], raw)})
    R = pd.DataFrame(rows)
    n_games, n_lines = (int(R.game_id.nunique()), len(R)) if len(R) else (0, 0)
    out = {**base, "games": n_games, "lines": n_lines, "games_needed": max(0, MIN_GAMES - n_games),
           "lines_needed": max(0, MIN_LINES - n_lines)}
    if not len(R):
        out["status"] = "PENDING"
        return out
    y = R.y.to_numpy()

    def blk(q):
        yy = q.y.to_numpy()
        d_ll = _ll(q.p_c2, yy) - _ll(q.p_page, yy)
        d_br = (q.p_c2 - yy) ** 2 - (q.p_page - yy) ** 2
        return {"n": int(len(q)), "games": int(q.game_id.nunique()), "real_over_rate": _r(yy.mean()),
                "pct_over_page": _r(100 * np.mean(q.p_page > .5), 1), "pct_over_c2": _r(100 * np.mean(q.p_c2 > .5), 1),
                "logloss_page": _r(_ll(q.p_page, yy).mean()), "logloss_c2": _r(_ll(q.p_c2, yy).mean()),
                "logloss_raw": _r(_ll(q.p_raw, yy).mean()), "logloss_book": _r(_ll(q.book, yy).mean()),
                "logloss_diff": _r(d_ll.mean()), "logloss_diff_ci95": _ci(d_ll, q.game_id),
                "brier_diff": _r(d_br.mean()), "brier_diff_ci95": _ci(d_br, q.game_id)}
    out["all"] = blk(R)
    out["all"]["reliability_page"] = reliab(R.p_page.to_numpy(), y)
    out["all"]["reliability_c2"] = reliab(R.p_c2.to_numpy(), y)
    out["categories"] = {c: blk(R[R.cat == c]) for c in CATS if (R.cat == c).sum() >= 10}
    out["markets"] = {m: blk(R[R.mk == m]) for m in MKTS if (R.mk == m).sum() >= 10}
    a = out["all"]
    ok = a["logloss_diff_ci95"] is not None and a["logloss_diff_ci95"][1] < 0 and a["brier_diff"] < 0
    for grp, mins in ((out["categories"], CAT_MIN), (out["markets"], MKT_MIN)):
        for v in grp.values():
            if v["n"] >= mins:
                ok = ok and v["logloss_diff_ci95"] is not None and v["logloss_diff_ci95"][1] <= GUARD
    out["status"] = "PENDING" if (n_games < MIN_GAMES or n_lines < MIN_LINES) else ("MEETS_CRITERIA" if ok else "DOES_NOT_MEET_CRITERIA")
    return _clean(out)


if __name__ == "__main__":
    res = compare()
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    json.dump(res, open(sys.argv[1], "w"), indent=1, default=str)
    print(json.dumps({k: res.get(k) for k in ("status", "games", "lines", "games_needed")}))
