"""Prospective market ledger (append-only) + evaluation. Never edits earlier rows, never promotes a model.

For every settled PROSPECTIVE game and every real two-way quote pair:
  decision line/price = latest quote captured at or before the frozen snapshot's creation (what was known then)
  closing line/price  = latest quote captured strictly before tip
  model probability from the frozen distribution AT THE DECISION LINE; EV at the decision price
  outcome over/under/push at the decision line from the official settlement; projection error = actual - mean
Rows live in data/odds/prospective_ledger.db (prices are licensed: encrypted in the public state branch).
Summary (aggregates only) -> data/odds/ledger_summary.json: per market n, Brier, log loss (model vs decision no-vig
vs closing no-vig), calibration bins, flat-stake ROI at decision prices, push rate, bootstrap 95% intervals, and the
same metrics split into the earlier and later half of the sample (temporal separation)."""
import json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timezone
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.odds.markets import PLAYER_MARKETS
from nba_platform.odds.pricing import ev_per_unit, no_vig_pair
from nba_platform.odds.store import OddsStore
from nba_platform.odds.value import side_probs

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
SCHEMA = """CREATE TABLE IF NOT EXISTS ledger (
  snapshot_id TEXT, game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, market TEXT, team_side TEXT, player_id TEXT,
  side TEXT, decision_captured_at TEXT, decision_line REAL, decision_price INTEGER, decision_price_other INTEGER,
  closing_captured_at TEXT, closing_line REAL, closing_price INTEGER, closing_price_other INTEGER,
  p_model REAL, p_push REAL, ev REAL, projection_mean REAL, actual REAL, projection_error REAL, outcome TEXT,
  recorded_at TEXT, PRIMARY KEY (snapshot_id, provider, book, market, team_side, player_id, side));
CREATE TRIGGER IF NOT EXISTS trg_led_upd BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_led_del BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;"""
OPP = {"over": "under", "under": "over", "home": "away", "away": "home"}


def _pairs(quotes):
    out = defaultdict(dict)
    for q in quotes:
        if q["match_status"] in ("MATCHED", "MATCHED_FUZZY"):
            out[(q["provider"], q["book"], q["market"], q["team_side"] or "", q["player_id"] or "")][q["side"]] = q
    return out


def build(D=D, now=None):
    now = now or datetime.now(timezone.utc)
    odb = os.path.join(D, "odds", "odds.db")
    if not os.path.exists(odb):
        return 0
    st = OddsStore(odb)
    L = sqlite3.connect(os.path.join(D, "odds", "prospective_ledger.db")); L.executescript(SCHEMA)
    c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    added = 0
    for g in c.execute("""SELECT * FROM games WHERE status=3 AND game_id IN
                          (SELECT DISTINCT game_id FROM settlements WHERE category='PROSPECTIVE')"""):
        sets = {(s["component"], s["player_id"], s["market"]): dict(s) for s in
                c.execute("SELECT * FROM settlements WHERE game_id=? AND category='PROSPECTIVE'", (g["game_id"],))}
        any_s = next(iter(sets.values()))
        sid, lab = any_s["snapshot_id"], any_s["settled_label"]
        made = c.execute("SELECT created_at FROM forecast_snapshots WHERE snapshot_id=?", (sid,)).fetchone()[0]
        dec = _pairs(st.current(game_id=g["game_id"], at=made))               # known when the forecast was frozen
        clo = _pairs(st.current(game_id=g["game_id"], before=g["tip_utc"]))    # closing
        gd = {r["market"]: (r["lo"], json.loads(r["counts"])) for r in
              c.execute("SELECT * FROM game_distributions WHERE snapshot_id=? AND scenario=?", (sid, lab))}
        hs, as_ = g["home_score"], g["away_score"]
        for key, sides in dec.items():
            prov, book, mk, ts, pid = key
            for side, q in sides.items():
                other = sides.get(OPP.get(side))
                if other is None or L.execute("SELECT 1 FROM ledger WHERE snapshot_id=? AND provider=? AND book=? AND market=? AND team_side=? AND player_id=? AND side=?",
                                               (sid, prov, book, mk, ts, pid, side)).fetchone():
                    continue
                line = q["line"]
                if mk in PLAYER_MARKETS:
                    s = sets.get(("PROPS", pid, mk))
                    dr = c.execute("SELECT lo, counts FROM prop_distributions WHERE snapshot_id=? AND player_id=? AND scenario=? AND market=?",
                                   (sid, pid, lab, mk)).fetchone()
                    if not s or s["actual"] is None or not dr:
                        continue
                    pr = side_probs(mk, side, line, {mk: (dr[0], json.loads(dr[1]))})
                    actual, mean = s["actual"], s["pred_mean"]
                else:
                    if not gd:
                        continue
                    pr = side_probs(mk, f"{ts}:{side}" if mk == "TEAM_TOTAL" else side, line, gd)
                    margin = hs - as_
                    actual = {"ML": margin, "SPREAD": margin, "TOTAL": hs + as_}.get(mk, hs if ts == "home" else as_)
                    mean = None
                if pr is None:
                    continue
                # outcome at the decision line, from the side's own perspective
                if mk == "ML":
                    v = margin if side == "home" else -margin
                    outcome = "win" if v > 0 else "loss"
                elif mk == "SPREAD":
                    v = (margin if side == "home" else -margin) + line
                    outcome = "push" if v == 0 else ("win" if v > 0 else "loss")
                else:
                    outcome = "push" if actual == line else ("win" if (actual > line) == (side == "over") else "loss")
                cq = (clo.get(key) or {}).get(side)
                co = (clo.get(key) or {}).get(OPP.get(side))
                L.execute("INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (sid, g["game_id"], g["tip_utc"], prov, book, mk, ts, pid, side, q["captured_at"], line, q["price"], other["price"],
                           cq and cq["captured_at"], cq and cq["line"], cq and cq["price"], co and co["price"],
                           pr["win"], pr["push"], ev_per_unit(pr["win"], pr["push"], q["price"]), mean, actual,
                           None if mean is None else actual - mean, outcome, now.isoformat()))
                added += 1
    L.commit()
    return added


def _boot(x, f, n=1000):
    if len(x) < 2:
        return [None, None]
    rng = np.random.default_rng(7)
    v = [f(x[rng.integers(0, len(x), len(x))]) for _ in range(n)]
    return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]


def summarize(D=D):
    p = os.path.join(D, "odds", "prospective_ledger.db")
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "markets": {},
           "rule": "decision = quote known at snapshot creation; closing = last quote before tip; pushes excluded from Brier/log loss"}
    if not os.path.exists(p):
        out["n_total"] = 0
        return out
    L = sqlite3.connect(p); L.row_factory = sqlite3.Row
    rows = [dict(r) for r in L.execute("SELECT * FROM ledger ORDER BY tip_utc")]
    out["n_total"] = len(rows)
    by = defaultdict(list)
    for r in rows:
        by[r["market"]].append(r)
    for mk, rs in by.items():
        nop = [r for r in rs if r["outcome"] != "push"]
        m = {"n": len(rs), "n_push": len(rs) - len(nop)}
        if nop:
            y = np.array([1.0 if r["outcome"] == "win" else 0.0 for r in nop])
            pm = np.clip([r["p_model"] / max(1e-9, 1 - r["p_push"]) for r in nop], 1e-4, 1 - 1e-4)
            pd = np.clip([no_vig_pair(r["decision_price"], r["decision_price_other"])[0] for r in nop], 1e-4, 1 - 1e-4)
            cl = [r for r in nop if r["closing_price"] is not None and r["closing_price_other"] is not None and r["closing_line"] == r["decision_line"]]
            ll = lambda p_, y_: -(y_ * np.log(p_) + (1 - y_) * np.log(1 - p_))
            m.update({"brier_model": float(np.mean((pm - y) ** 2)), "brier_ci95": _boot((pm - y) ** 2, np.mean),
                      "logloss_model": float(np.mean(ll(pm, y))), "logloss_decision_novig": float(np.mean(ll(pd, y))),
                      "logloss_diff_ci95": _boot(ll(pm, y) - ll(pd, y), np.mean),
                      "calibration": [{"bin": f"{a:.1f}-{a + .1:.1f}", "n": int(((pm >= a) & (pm < a + .1)).sum()),
                                       "p_mean": float(pm[(pm >= a) & (pm < a + .1)].mean()) if ((pm >= a) & (pm < a + .1)).any() else None,
                                       "hit_rate": float(y[(pm >= a) & (pm < a + .1)].mean()) if ((pm >= a) & (pm < a + .1)).any() else None}
                                      for a in np.arange(0, 1, .1)]})
            if cl:
                yc = np.array([1.0 if r["outcome"] == "win" else 0.0 for r in cl])
                pc = np.clip([no_vig_pair(r["closing_price"], r["closing_price_other"])[0] for r in cl], 1e-4, 1 - 1e-4)
                pmc = np.clip([r["p_model"] / max(1e-9, 1 - r["p_push"]) for r in cl], 1e-4, 1 - 1e-4)
                m.update({"n_with_closing_same_line": len(cl), "logloss_closing_novig": float(np.mean(ll(pc, yc))),
                          "logloss_model_vs_closing_diff_ci95": _boot(ll(pmc, yc) - ll(pc, yc), np.mean)})
            half = len(nop) // 2
            m["temporal"] = {"first_half_brier": float(np.mean((pm[:half] - y[:half]) ** 2)) if half else None,
                             "second_half_brier": float(np.mean((pm[half:] - y[half:]) ** 2)) if len(nop) - half else None}
        profit = np.array([(r["decision_price"] / 100 if r["decision_price"] > 0 else 100 / -r["decision_price"]) if r["outcome"] == "win"
                           else (0.0 if r["outcome"] == "push" else -1.0) for r in rs])
        m["flat_roi_all_sides"] = float(profit.mean()) if len(profit) else None
        pos = np.array([pr_ for pr_, r in zip(profit, rs) if (r["ev"] or 0) > 0])
        m["flat_roi_ev_positive"] = float(pos.mean()) if len(pos) else None
        m["flat_roi_ev_positive_ci95"] = _boot(pos, np.mean) if len(pos) > 1 else [None, None]
        err = np.array([r["projection_error"] for r in rs if r["projection_error"] is not None])
        if len(err):
            m["projection_mae"] = float(np.mean(np.abs(err)))
        out["markets"][mk] = m
    return out


if __name__ == "__main__":
    n = build()
    s = summarize()
    s["added_this_run"] = n
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    json.dump(s, open(os.path.join(D, "odds", "ledger_summary.json"), "w"), indent=1, default=str)
    print(json.dumps({"added": n, "n_total": s["n_total"], "markets": {k: v["n"] for k, v in s["markets"].items()}}))
