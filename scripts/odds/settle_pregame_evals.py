"""Settle the immutable pregame quote evaluations (data/odds/pregame_evals.db) against final boxes: OFFICIAL NBA boxes, or alternate boxes accepted by scripts/results_cycle.py
(provider verified against official boxes); the source is stored per row.

Per (game, provider, book, market, team/player, side): decision = FIRST capture recorded before tip (with the model
probability of the snapshot in force), closing = LAST capture before tip. Outcome at the decision line:
  player props: VOID if the player did not play (book rule: no action), else win / loss / push from the official stat
  ML / SPREAD / TOTAL / TEAM_TOTAL: from the official final score
A row is settled only when the official box exists; otherwise it stays pending. Nothing earlier is modified.
Summary (aggregates only) -> data/odds/pregame_eval_summary.json: Over and Under separately (and home/away for
game markets): n, pushes, voids, Brier, log loss vs the decision no-vig, calibration bins, flat-stake ROI at the
decision price, CLV vs the closing no-vig, all with game-clustered bootstrap 95% intervals."""
import gzip, json, os, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timezone
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.odds.pricing import american_to_decimal, no_vig_pair

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
STAT = {"PTS": ("points",), "REB": ("reboundsTotal",), "AST": ("assists",), "3PM": ("threePointersMade",),
        "PRA": ("points", "reboundsTotal", "assists"), "PR": ("points", "reboundsTotal"), "PA": ("points", "assists"),
        "RA": ("reboundsTotal", "assists"), "FGA": ("fieldGoalsAttempted",), "FGM": ("fieldGoalsMade",), "3PA": ("threePointersAttempted",)}
SCHEMA = """CREATE TABLE IF NOT EXISTS settled (game_id TEXT, provider TEXT, book TEXT, market TEXT, team_side TEXT, player_id TEXT, side TEXT,
  decision_captured_at TEXT, line REAL, price INTEGER, price_other INTEGER, p_model REAL, p_push REAL, reliability TEXT,
  closing_captured_at TEXT, closing_line REAL, closing_price INTEGER, closing_price_other INTEGER,
  actual REAL, outcome TEXT, source TEXT, settled_at TEXT, snapshot_id TEXT, snapshot_created_at TEXT, decision_codes TEXT,
  PRIMARY KEY (game_id, provider, book, market, team_side, player_id, side));
CREATE TRIGGER IF NOT EXISTS trg_ps_upd BEFORE UPDATE ON settled BEGIN SELECT RAISE(ABORT,'settled is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ps_del BEFORE DELETE ON settled BEGIN SELECT RAISE(ABORT,'settled is append-only'); END;"""


def outcome(side, actual, line):
    if actual == line:
        return "push"
    over = actual > line
    return "win" if (over if side == "over" else not over) else "loss"


def boot(per_game, f=np.mean, n=2000):
    gs = [g for g in per_game if len(per_game[g])]          # arrays: test length, never truthiness
    if len(gs) < 5:
        return [None, None]
    rng = np.random.default_rng(3)
    vals = []
    for _ in range(n):
        pick = rng.integers(0, len(gs), len(gs))
        vals.append(f(np.concatenate([per_game[gs[i]] for i in pick])))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def settle(D=D):
    ep = os.path.join(D, "odds", "pregame_evals.db")
    if not os.path.exists(ep):
        return 0, 0
    E = sqlite3.connect(f"file:{ep}?mode=ro", uri=True); E.row_factory = sqlite3.Row
    S = sqlite3.connect(os.path.join(D, "odds", "pregame_settled.db")); S.executescript(SCHEMA)
    have_cols = {r[1] for r in S.execute("PRAGMA table_info(settled)")}
    for col in ("snapshot_id", "snapshot_created_at", "decision_codes"):          # V21: link every settlement to its snapshot
        if col not in have_cols:
            S.execute(f"ALTER TABLE settled ADD COLUMN {col} TEXT")
    from nba_platform.results.finals import final_boxes, final_scores, source_text
    boxes = final_boxes(D)
    scores = final_scores(D, boxes)
    groups = defaultdict(list)
    for r in E.execute("SELECT * FROM evals WHERE captured_at < tip_utc ORDER BY captured_at"):
        groups[(r["game_id"], r["provider"], r["book"], r["market"], r["team_side"], r["player_id"], r["side"])].append(dict(r))
    added = pending = 0
    now = datetime.now(timezone.utc).isoformat()
    for key, rs in groups.items():
        gid, prov, book, mk, ts, pid, side = key
        if S.execute("SELECT 1 FROM settled WHERE game_id=? AND provider=? AND book=? AND market=? AND team_side=? AND player_id=? AND side=?", key).fetchone():
            continue
        b = boxes.get(gid)
        sc = scores.get(gid)
        # player props need a box; game markets need only the final score
        if (b is None and rs[0]["kind"] == "PLAYER") or sc is None:
            pending += 1
            continue
        d, c = rs[0], rs[-1]
        hs, as_ = sc["home"], sc["away"]
        if rs[0]["kind"] == "PLAYER":
            p = next((p for t in ("homeTeam", "awayTeam") for p in b[t]["players"] if f"P{p['personId']}" == pid), None)
            if p is not None and str(p.get("played")) == "?":
                pending += 1                     # may have played seconds: neither void nor settled on a doubtful record
                continue
            if b.get("_source", "NBA_OFFICIAL") != "NBA_OFFICIAL" and p is None:
                pending += 1                     # absent from an alternate box: not proof of a DNP
                continue
            if p is None or str(p.get("played", "0")) != "1":
                actual, oc = None, "void"
            else:
                st = p.get("statistics") or {}
                actual = float(sum(st.get(k, 0) or 0 for k in STAT[mk]))
                oc = outcome(side, actual, d["line"])
        else:
            margin = hs - as_
            if mk == "ML":
                actual = margin; oc = "win" if (margin > 0) == (side == "home") else "loss"
            elif mk == "SPREAD":
                actual = margin; v = (margin if side == "home" else -margin) + d["line"]
                oc = "push" if v == 0 else ("win" if v > 0 else "loss")
            else:
                actual = float(hs + as_ if mk == "TOTAL" else (hs if ts == "home" else as_)); oc = outcome(side, actual, d["line"])
        S.execute("""INSERT INTO settled (game_id, provider, book, market, team_side, player_id, side, decision_captured_at, line, price,
                     price_other, p_model, p_push, reliability, closing_captured_at, closing_line, closing_price, closing_price_other, actual,
                     outcome, source, settled_at, snapshot_id, snapshot_created_at, decision_codes)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (gid, prov, book, mk, ts, pid, side, d["captured_at"], d["line"], d["price"], d["price_other"], d["p_model"], d["p_push"],
                   d["reliability"], c["captured_at"], c["line"], c["price"], c["price_other"], actual, oc,
                   source_text(b) if b is not None else sc["source"], now, d.get("snapshot_id"), d.get("snapshot_created_at"), d.get("codes")))
        added += 1
    S.commit()
    return added, pending


def summarize(D=D):
    sp = os.path.join(D, "odds", "pregame_settled.db")
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "group": "PROSPECTIVE (quotes captured before tip)",
           "rule": "decision = first capture before tip; closing = last capture before tip; voids and pushes excluded from Brier/log loss/ROI",
           "n_total": 0, "by_side": {}}
    if not os.path.exists(sp):
        return out
    S = sqlite3.connect(sp); S.row_factory = sqlite3.Row
    rows = [dict(r) for r in S.execute("SELECT * FROM settled")]
    # V23: evaluate from the permanent ledger (current revision), where each quote is paired with the snapshot in force
    # at its capture; quotes without such a snapshot keep their result but carry no model probability
    lp = os.path.join(D, "odds", "settlement_ledger.db")
    if os.path.exists(lp):
        Lc = sqlite3.connect(f"file:{lp}?mode=ro", uri=True); Lc.row_factory = sqlite3.Row
        try:
            rows = [{**dict(r), "outcome": r["outcome"].lower(), "team_side": r["team_side"] or "", "player_id": r["player_id"] or ""}
                    for r in Lc.execute("SELECT * FROM ledger_current")]
        except sqlite3.Error:
            pass
        Lc.close()
    out["n_total"] = len(rows)
    out["counts"] = {"quote_sides_settled": len(rows),
                     "markets_settled": len({(r["game_id"], r["book"], r["market"], r["team_side"], r["player_id"]) for r in rows}),
                     "unique_props_or_game_markets": len({(r["game_id"], r["market"], r["team_side"], r["player_id"]) for r in rows}),
                     "games": len({r["game_id"] for r in rows}),
                     "by_outcome": {k: sum(1 for r in rows if r["outcome"] == k) for k in ("win", "loss", "push", "void")},
                     "note": "a quote side is one side of one book's line; it is not a bet. Model evidence counts one decision per game/player/market."}
    out["voids"] = sum(1 for r in rows if r["outcome"] == "void")
    out["pushes"] = sum(1 for r in rows if r["outcome"] == "push")
    grp = defaultdict(list)
    for r in rows:
        grp[f"{'PROPS' if r['player_id'] else 'GAME'}:{r['side']}"].append(r)
    for k, rs in grp.items():
        live = [r for r in rs if r["outcome"] in ("win", "loss") and r["price_other"] is not None and r["p_model"] is not None]
        m = {"n": len(rs), "n_scored": len(live), "voids": sum(1 for r in rs if r["outcome"] == "void"), "pushes": sum(1 for r in rs if r["outcome"] == "push")}
        if live:
            y = np.array([1.0 if r["outcome"] == "win" else 0.0 for r in live])
            p = np.clip([r["p_model"] / max(1e-9, 1 - (r["p_push"] or 0)) for r in live], 1e-4, 1 - 1e-4)
            q = np.clip([no_vig_pair(r["price"], r["price_other"])[0] for r in live], 1e-4, 1 - 1e-4)
            ll = lambda a, yy: -(yy * np.log(a) + (1 - yy) * np.log(1 - a))
            prof = np.array([american_to_decimal(r["price"]) - 1 if r["outcome"] == "win" else -1.0 for r in live])
            per = defaultdict(list)
            for r, a, b, pr in zip(live, ll(p, y) - ll(q, y), (p - y) ** 2, prof):
                per[r["game_id"]].append((a, b, pr))
            pg = lambda i: {g: np.array([t[i] for t in v]) for g, v in per.items()}
            clv = [no_vig_pair(r["closing_price"], r["closing_price_other"])[0] - no_vig_pair(r["price"], r["price_other"])[0]
                   for r in live if r.get("closing_price") is not None and r.get("closing_price_other") is not None and r.get("closing_line") == r["line"]]
            m.update({"brier": float(np.mean((p - y) ** 2)), "brier_ci95": boot(pg(1)),
                      "logloss_model": float(np.mean(ll(p, y))), "logloss_book_novig": float(np.mean(ll(q, y))), "logloss_diff_ci95": boot(pg(0)),
                      "hit_rate": float(y.mean()), "mean_p_model": float(p.mean()),
                      "calibration": [{"bin": f"{a:.1f}-{a + .1:.1f}", "n": int(((p >= a) & (p < a + .1)).sum()),
                                       "p_mean": float(p[(p >= a) & (p < a + .1)].mean()) if ((p >= a) & (p < a + .1)).any() else None,
                                       "hit_rate": float(y[(p >= a) & (p < a + .1)].mean()) if ((p >= a) & (p < a + .1)).any() else None} for a in np.arange(0, 1, .1)],
                      "roi_flat": float(prof.mean()), "roi_ci95": boot(pg(2)),
                      "clv_mean": float(np.mean(clv)) if clv else None, "clv_n": len(clv)})
        out["by_side"][k] = m
    from nba_platform.reliability.model_evidence import by_market
    out["model_evidence"] = by_market(rows, no_vig_pair)
    return out


if __name__ == "__main__":
    a, p = settle()
    # V22 permanent ledger: stable ids, revisions, frozen projection, evaluation per settlement (one transaction)
    from nba_platform.results.ledger import update as ledger_update
    led = ledger_update(D)
    s = summarize()
    from nba_platform.results.ledger import metrics as ledger_metrics
    s.update({"added_this_run": a, "pending_groups": p, "ledger": led, "projection_error": ledger_metrics(D)})
    json.dump(s, open(os.path.join(D, "odds", "pregame_eval_summary.json"), "w"), indent=1, default=float)
    print(json.dumps({"added": a, "pending": p, "n_total": s["n_total"], "ledger": led, "sides": {k: v["n"] for k, v in s["by_side"].items()}}))
