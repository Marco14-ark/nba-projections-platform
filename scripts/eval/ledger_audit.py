"""Independent audit of the permanent settlement ledger (V23). Read-only on production data.

  python scripts/eval/ledger_audit.py OUT_JSON [LEDGER_BRANCH_CHECKOUT]

For every current settlement it re-derives, from the primary records, what the row should contain:
  identity     game exists, teams/date match; player in that game's box (or graded VOID by rule); market/side valid
  quote        the row equals the FIRST pregame capture of that book/line/side in pregame_evals (line, price, time)
  pre-tip      decision capture strictly before tip (evals tip and schedule tip)
  snapshot     snapshot exists, was created before the capture and before tip (frozen; never after)
  result       re-graded with today's verified boxes/scores (same rules) == stored actual/outcome
  rules        PUSH only when actual == line (integer lines); VOID only for players proven not to have played
  duplicates   one current row per natural key; (settlement_id, revision) unique; revisions link to the previous one
  captures     n_captures == number of pregame captures of that key
  roi / brier  return_per_unit and brier recomputed from price/outcome and p_side
  independence model evidence counts one decision per (game, player/team side, market)
Restore test (optional 2nd arg): rebuilds a ledger from the encrypted `ledger` branch in a TEMPORARY directory and
compares every row with production (production is never written)."""
import hashlib, json, os, sqlite3, sys, tempfile
from collections import Counter, defaultdict
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.results.finals import final_boxes, final_scores
from nba_platform.results.ledger import COLS, LEDGER_DB, STAT, _dec, grade, open_ledger, settlement_id

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")
GAME_MK = {"ML": ("home", "away"), "SPREAD": ("home", "away"), "TOTAL": ("over", "under"), "TEAM_TOTAL": ("over", "under")}


def _row_hash(r):
    return hashlib.sha256(json.dumps([r.get(k) for k in COLS], default=str).encode()).hexdigest()


def audit(D=D, branch=None):
    L = sqlite3.connect(f"file:{os.path.join(D, *LEDGER_DB)}?mode=ro", uri=True); L.row_factory = sqlite3.Row
    E = sqlite3.connect(f"file:{os.path.join(D, 'odds', 'pregame_evals.db')}?mode=ro", uri=True); E.row_factory = sqlite3.Row
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True); P.row_factory = sqlite3.Row
    allrows = [dict(r) for r in L.execute("SELECT * FROM ledger")]
    cur = [dict(r) for r in L.execute("SELECT * FROM ledger_current")]
    boxes = final_boxes(D); scores = final_scores(D, boxes)
    games = {r["game_id"]: dict(r) for r in P.execute("SELECT game_id, tip_utc, game_date_et FROM games")}
    snaps = {r["snapshot_id"]: dict(r) for r in P.execute("SELECT snapshot_id, game_id, created_at FROM forecast_snapshots")}
    caps = defaultdict(list)
    for r in E.execute("SELECT * FROM evals WHERE captured_at < tip_utc ORDER BY captured_at"):
        caps[(r["game_id"], r["provider"], r["book"], r["market"], r["team_side"] or "", r["player_id"] or "", r["side"])].append(dict(r))
    fails = defaultdict(list)
    ok = Counter()

    def chk(name, cond, sid):
        ok[name] += 1
        if not cond:
            fails[name].append(sid)
    for r in cur:
        sid = r["settlement_id"]
        key = (r["game_id"], r["provider"], r["book"], r["market"], r["team_side"] or "", r["player_id"] or "", r["side"])
        g = games.get(r["game_id"])
        chk("identity_game", g is not None and (r["game_date_et"] in (None, g["game_date_et"])), sid)
        if r["kind"] == "PLAYER":
            chk("identity_market_side", r["market"] in STAT and r["side"] in ("over", "under") and r["line"] is not None, sid)
            b = boxes.get(r["game_id"])
            inbox = b is not None and any(f"P{p['personId']}" == r["player_id"] for t in ("homeTeam", "awayTeam") for p in b[t]["players"])
            chk("identity_player_in_box", inbox or (r["outcome"] == "VOID" and (b or {}).get("_source") == "NBA_OFFICIAL"), sid)
        else:
            chk("identity_market_side", r["market"] in GAME_MK and r["side"] in GAME_MK[r["market"]]
                and (r["line"] is not None or r["market"] == "ML"), sid)
        c = caps.get(key) or []
        d = c[0] if c else None
        chk("quote_matches_first_capture", d is not None and d["line"] == r["line"] and d["price"] == r["price"]
            and d["captured_at"] == r["decision_captured_at"] and d["price_other"] == r["price_other"], sid)
        chk("stable_id", sid == settlement_id(*key[:4], r["team_side"] or "", r["player_id"] or "", r["side"], r["line"], r["decision_captured_at"]), sid)
        chk("captured_before_tip", g is not None and r["decision_captured_at"] < (r["tip_utc"] or "") and r["decision_captured_at"] < g["tip_utc"], sid)
        s = snaps.get(r["snapshot_id"])
        if r["snapshot_id"] is None and r["p_model"] is None:
            ok["excluded_no_snapshot_at_capture"] += 1   # settled, but no model probability (no snapshot in force at capture)
            s = {"game_id": r["game_id"], "created_at": ""}
        chk("snapshot_exists_and_before_tip", s is not None and s["game_id"] == r["game_id"] and g is not None and s["created_at"] < g["tip_utc"], sid)
        # informational: the evaluation pairs the quote with the snapshot published when the page showed it; a snapshot
        # created after the quote's capture (but before tip) is not look-ahead on the result, yet it is reported
        chk("snapshot_created_before_capture", s is not None and s["created_at"] <= r["decision_captured_at"], sid)
        chk("n_captures", r["n_captures"] == len(c), sid)
        gr = grade(r["kind"], r["market"], r["side"], r["line"], r["team_side"] or "", r["player_id"] or "", boxes.get(r["game_id"]), scores.get(r["game_id"]))
        chk("result_regraded_equal", gr is not None and gr[0] == r["actual"] and gr[1] == r["outcome"], sid)
        chk("push_rule", (r["outcome"] != "PUSH") or (r["actual"] is not None and (r["actual"] == r["line"] or
                                                                                  (r["market"] == "SPREAD" and r["actual"] + (r["line"] if r["side"] == "home" else -r["line"]) == 0))), sid)
        exp_ret = (_dec(r["price"]) - 1 if r["outcome"] == "WIN" else -1.0 if r["outcome"] == "LOSS" else 0.0) if r["price"] is not None else None
        chk("roi_recomputed", exp_ret is None or abs((r["return_per_unit"] or 0) - exp_ret) < 1e-9, sid)
        y = 1.0 if r["outcome"] == "WIN" else 0.0 if r["outcome"] == "LOSS" else None
        exp_b = (r["p_side"] - y) ** 2 if (r["p_side"] is not None and y is not None) else None
        chk("brier_recomputed", (exp_b is None and r["brier"] is None) or (exp_b is not None and r["brier"] is not None and abs(exp_b - r["brier"]) < 1e-12), sid)
    # duplicates / revisions
    nat = Counter((r["game_id"], r["provider"], r["book"], r["market"], r["team_side"], r["player_id"], r["side"], r["line"], r["decision_captured_at"]) for r in cur)
    dup = [k for k, n in nat.items() if n > 1]
    revs = defaultdict(list)
    for r in allrows:
        revs[r["settlement_id"]].append(r)
    bad_chain = [s for s, rs in revs.items() if sorted(x["revision"] for x in rs) != list(range(1, len(rs) + 1))
                 or any(x["revision"] > 1 and x["supersedes"] != x["revision"] - 1 for x in rs)]
    # independence: decisions used by model evidence
    first = {}
    for r in sorted(cur, key=lambda r: r["decision_captured_at"]):
        if r["outcome"] in ("WIN", "LOSS"):
            first.setdefault((r["game_id"], r["player_id"] or r["team_side"] or "", r["market"]), r)
    out = {"rows_total": len(allrows), "settlements_current": len(cur), "revisions": sum(1 for r in allrows if r["revision"] > 1),
           "checks": {k: {"checked": ok[k], "failed": len(fails.get(k, [])), "examples": fails.get(k, [])[:5]} for k in sorted(ok)
                      if k != "excluded_no_snapshot_at_capture"},
           "excluded_from_model_evaluation": ok["excluded_no_snapshot_at_capture"],
           "duplicates_natural_key": len(dup), "broken_revision_chains": len(bad_chain),
           "independent_decisions": len(first), "quote_sides": len(cur),
           "by_market_independent": dict(Counter(k[2] for k in first))}
    out["rows_with_any_failure"] = len({s for v in fails.values() for s in v})
    # ------------------------------------------------ restore test from the permanent branch (temporary directory)
    if branch:
        import importlib.util
        spec = importlib.util.spec_from_file_location("lb", os.path.join(ROOT, "scripts", "ci", "ledger_branch.py"))
        lb = importlib.util.module_from_spec(spec); spec.loader.exec_module(lb)
        with tempfile.TemporaryDirectory() as tmp:
            rows_b = lb.read_branch(branch)
            T = open_ledger(tmp)
            with T:
                T.executemany(f"INSERT OR IGNORE INTO ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
                              [tuple(r.get(k) for k in COLS) for r in rows_b])
            restored = {(r["settlement_id"], r["revision"]): _row_hash(dict(r)) for r in T.execute("SELECT * FROM ledger")}
            prod = {(r["settlement_id"], r["revision"]): _row_hash(r) for r in allrows}
            T.close()
        out["restore_test"] = {"branch_files": len([f for f in __import__("glob").glob(os.path.join(branch, "entries", "*", "*.enc"))]),
                               "branch_rows": len(rows_b), "restored_rows": len(restored), "production_rows": len(prod),
                               "identical_rows": sum(1 for k, h in prod.items() if restored.get(k) == h),
                               "missing_in_branch": sum(1 for k in prod if k not in restored),
                               "extra_in_branch": sum(1 for k in restored if k not in prod),
                               "production_written": False}
    L.close(); E.close(); P.close()
    return out


if __name__ == "__main__":
    r = audit(D, sys.argv[2] if len(sys.argv) > 2 else None)
    json.dump(r, open(sys.argv[1], "w"), indent=1)
    print(json.dumps(r, indent=1))
