"""Permanent settlement ledger (V22).

One row per (decision quote, model) settlement, immutable. Identity is a stable hash, so re-running never duplicates.
A corrected result never edits a row: a new REVISION is appended that names the revision it supersedes.

Decision quote: the FIRST capture before tip of one book's line for one side (later captures of the same line are
kept as `n_captures`, never counted as extra observations). Projection and probabilities come from the frozen
snapshot that was in force at that capture. Nothing captured at/after tip is ever settled.

Outcome rules (same as the V21 settlement):
  player props  VOID when the box proves the player did not play; PENDING when the player is absent from an alternate
                box or marked '?' (may have played seconds); else WIN / LOSS / PUSH from the box statistic.
  ML / SPREAD / TOTAL / TEAM_TOTAL  from the verified final score (box or verified score source).
A missing box or score keeps the quote PENDING (it is not written to the ledger until it can be graded)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone

STAT = {"PTS": ("points",), "REB": ("reboundsTotal",), "AST": ("assists",), "3PM": ("threePointersMade",),
        "PRA": ("points", "reboundsTotal", "assists"), "PR": ("points", "reboundsTotal"), "PA": ("points", "assists"),
        "RA": ("reboundsTotal", "assists"), "FGA": ("fieldGoalsAttempted",), "FGM": ("fieldGoalsMade",),
        "3PA": ("threePointersAttempted",)}
CHAMPION = "STACK_V2_ENV"
LEDGER_DB = ("odds", "settlement_ledger.db")       # under data/: licensed prices -> encrypted in the public state branch

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
  settlement_id TEXT NOT NULL, revision INTEGER NOT NULL, supersedes INTEGER, revision_reason TEXT,
  game_id TEXT NOT NULL, game_date_et TEXT, tip_utc TEXT, home TEXT, away TEXT,
  kind TEXT NOT NULL, market TEXT NOT NULL, player_id TEXT, player_name TEXT, team TEXT, team_side TEXT,
  side TEXT NOT NULL, line REAL, provider TEXT NOT NULL, book TEXT NOT NULL,
  price INTEGER, price_other INTEGER, decision_captured_at TEXT NOT NULL, n_captures INTEGER, quote_validation TEXT,
  model TEXT NOT NULL, snapshot_id TEXT, snapshot_created_at TEXT, projection REAL, projection_scenario TEXT,
  p_model REAL, p_push REAL, p_side REAL, p_novig_side REAL,
  closing_line REAL, closing_price INTEGER, closing_captured_at TEXT,
  actual REAL, outcome TEXT NOT NULL, result_source TEXT, settled_at TEXT NOT NULL,
  proj_error REAL, brier REAL, return_per_unit REAL, novig_diff REAL,
  PRIMARY KEY (settlement_id, revision));
CREATE TRIGGER IF NOT EXISTS trg_ledger_upd BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ledger_del BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;
CREATE VIEW IF NOT EXISTS ledger_current AS
  SELECT l.* FROM ledger l JOIN (SELECT settlement_id, MAX(revision) r FROM ledger GROUP BY settlement_id) m
  ON l.settlement_id = m.settlement_id AND l.revision = m.r;
"""
COLS = ["settlement_id", "revision", "supersedes", "revision_reason", "game_id", "game_date_et", "tip_utc", "home", "away",
        "kind", "market", "player_id", "player_name", "team", "team_side", "side", "line", "provider", "book", "price",
        "price_other", "decision_captured_at", "n_captures", "quote_validation", "model", "snapshot_id", "snapshot_created_at",
        "projection", "projection_scenario", "p_model", "p_push", "p_side", "p_novig_side", "closing_line", "closing_price",
        "closing_captured_at", "actual", "outcome", "result_source", "settled_at", "proj_error", "brier", "return_per_unit",
        "novig_diff"]
GRADE_FIELDS = ("actual", "outcome", "result_source")


def settlement_id(gid, provider, book, market, team_side, player_id, side, line, decision_captured_at, model=CHAMPION) -> str:
    key = "|".join(str(x if x is not None else "") for x in (gid, provider, book, market, team_side, player_id, side,
                                                              line, decision_captured_at, model))
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def _ou(side, actual, line):
    if actual == line:
        return "PUSH"
    over = actual > line
    return "WIN" if (over if side == "over" else not over) else "LOSS"


def grade(kind, market, side, line, team_side, player_id, box, score):
    """-> (actual, OUTCOME, source) or None while it cannot be graded (stays PENDING)."""
    if score is None or (kind == "PLAYER" and box is None):
        return None
    if kind == "PLAYER":
        p = next((p for t in ("homeTeam", "awayTeam") for p in box[t]["players"] if f"P{p['personId']}" == player_id), None)
        if p is not None and str(p.get("played")) == "?":
            return None                                   # may have played seconds: neither void nor graded
        if box.get("_source", "NBA_OFFICIAL") != "NBA_OFFICIAL" and p is None:
            return None                                   # absent from an alternate box is not proof of a DNP
        src = _src(box)
        if p is None or str(p.get("played", "0")) != "1":
            return None, "VOID", src                      # did not play: book rule 'no action'
        st = p.get("statistics") or {}
        if any(st.get(k) is None for k in STAT[market]):
            return None                                   # incomplete box for this market: never assume zero
        actual = float(sum(st[k] for k in STAT[market]))
        return actual, _ou(side, actual, line), src
    hs, as_ = score["home"], score["away"]
    margin = hs - as_
    if market == "ML":
        return float(margin), ("WIN" if (margin > 0) == (side == "home") else "LOSS"), score["source"]
    if market == "SPREAD":
        v = (margin if side == "home" else -margin) + line
        return float(margin), ("PUSH" if v == 0 else ("WIN" if v > 0 else "LOSS")), score["source"]
    actual = float(hs + as_ if market == "TOTAL" else (hs if team_side == "home" else as_))
    return actual, _ou(side, actual, line), score["source"]


def decision_row(rs: list[dict]) -> dict:
    """The decision is the FIRST pregame capture of the line, paired with the snapshot that was in force at that capture
    (latest snapshot created at or before the capture). The page records a quote once per published snapshot, so
    the same capture can appear with several snapshots; one created after the capture is never used (V23 audit:
    pairing with a later snapshot gave the model information the quoted price did not have). If no snapshot in force
    at the capture was recorded, the quote is still settled but has no model probability (excluded from evaluation)."""
    t0 = rs[0]["captured_at"]
    same = [r for r in rs if r["captured_at"] == t0]
    ok = [r for r in same if r.get("snapshot_created_at") and r["snapshot_created_at"] <= t0]
    if ok:
        return {**max(ok, key=lambda r: r["snapshot_created_at"]), "_snapshot_at_capture": True}
    return {**same[0], "_snapshot_at_capture": False}


def _src(box):
    from .finals import source_text
    return source_text(box)


def _dec(a):
    a = float(a)
    return 1 + (a / 100 if a > 0 else 100 / -a)


def _novig(p, o):
    i = 1 / _dec(p)
    j = 1 / _dec(o)
    return i / (i + j)


def _projection(P, snapshot_id, kind, market, player_id, team_side):
    """Frozen projection of the snapshot in force (published scenario: MIXTURE, else BASE, else the first)."""
    if P is None or not snapshot_id:
        return None, None
    try:
        if kind == "PLAYER":
            rows = {r[0]: r[1] for r in P.execute("SELECT scenario, mean FROM prop_forecasts WHERE snapshot_id=? AND player_id=? AND market=?",
                                                  (snapshot_id, player_id, market))}
            for sc in ("MIXTURE", "BASE"):
                if sc in rows:
                    return rows[sc], sc
            return (rows[sorted(rows)[0]], sorted(rows)[0]) if rows else (None, None)
        r = P.execute("SELECT payload FROM game_market_forecasts WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        if not r:
            return None, None
        pay = json.loads(r[0])
        lab = "MIX" if "MIX" in pay else sorted(pay)[0]
        m = pay[lab]["markets"]
        h, a = m["projected_home"], m["projected_away"]
        val = {"ML": h - a, "SPREAD": h - a, "TOTAL": h + a}.get(market, h if team_side == "home" else a)
        return float(val), lab
    except (sqlite3.Error, KeyError, ValueError, TypeError):
        return None, None


def open_ledger(D) -> sqlite3.Connection:
    p = os.path.join(D, *LEDGER_DB)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    L = sqlite3.connect(p)
    L.row_factory = sqlite3.Row
    L.executescript(SCHEMA)
    return L


def update(D, now: str | None = None, boxes=None, scores=None) -> dict:
    """Append new settlements and revisions. All writes of one run are ONE transaction (a crash mid-save leaves the
    ledger exactly as before; the next run redoes the work idempotently)."""
    from .finals import final_boxes, final_scores
    now = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    ep = os.path.join(D, "odds", "pregame_evals.db")
    out = {"added": 0, "revised": 0, "pending": 0, "skipped_post_tip": 0}
    if not os.path.exists(ep):
        return out
    boxes = final_boxes(D) if boxes is None else boxes
    scores = final_scores(D, boxes) if scores is None else scores
    E = sqlite3.connect(f"file:{ep}?mode=ro", uri=True)
    E.row_factory = sqlite3.Row
    pp = os.path.join(D, "live", "prospective.db")
    P = sqlite3.connect(f"file:{pp}?mode=ro", uri=True) if os.path.exists(pp) else None
    meta, names = {}, {}
    if P is not None:
        tri = {r[0]: r[1] for r in P.execute("SELECT team_id, tricode FROM teams")}
        for g in P.execute("SELECT game_id, game_date_et, home_team_id, away_team_id FROM games"):
            meta[g[0]] = (g[1], tri.get(g[2]), tri.get(g[3]))
        names = {r[0]: r[1] for r in P.execute("SELECT player_id, full_name FROM players")} if _has_col(P, "players", "full_name") else {}
    groups = defaultdict(list)
    out["skipped_post_tip"] = E.execute("SELECT COUNT(*) FROM evals WHERE captured_at >= tip_utc").fetchone()[0]
    for r in E.execute("SELECT * FROM evals WHERE captured_at < tip_utc ORDER BY captured_at"):
        groups[(r["game_id"], r["provider"], r["book"], r["market"], r["team_side"], r["player_id"], r["side"])].append(dict(r))
    L = open_ledger(D)
    latest = {r["settlement_id"]: dict(r) for r in L.execute("SELECT * FROM ledger_current")}
    rows = []
    for (gid, prov, book, mk, ts, pid, side), rs in groups.items():
        d, c = decision_row(rs), rs[-1]
        sid = settlement_id(gid, prov, book, mk, ts, pid, side, d["line"], d["captured_at"])
        g = grade(d["kind"], mk, side, d["line"], ts, pid, boxes.get(gid), scores.get(gid))
        if g is None:
            if sid not in latest:
                out["pending"] += 1
            continue
        actual, oc, src = g
        prev = latest.get(sid)
        snap_ok = d["_snapshot_at_capture"]
        model_fields = (d.get("snapshot_id") if snap_ok else None)
        same_model = prev is not None and prev["snapshot_id"] == model_fields
        if prev and same_model and prev["outcome"] == oc and prev["actual"] == actual:
            continue                                     # nothing changed (a different source label alone is no revision)
        reason = None
        if prev:
            reason = "RESULT_CORRECTED" if (prev["outcome"] != oc or prev["actual"] != actual) else (
                "DECISION_SNAPSHOT_CORRECTED" if snap_ok else "NO_SNAPSHOT_AT_CAPTURE")
        p_model = d["p_model"] if snap_ok else None     # a snapshot created after the quote's capture is never paired
        p_side = p_model / max(1e-9, 1 - (d["p_push"] or 0)) if p_model is not None else None
        q = _novig(d["price"], d["price_other"]) if d["price"] is not None and d["price_other"] is not None else None
        proj, scen = _projection(P, model_fields, d["kind"], mk, pid, ts)
        y = 1.0 if oc == "WIN" else 0.0 if oc == "LOSS" else None
        gd, home, away = meta.get(gid, (None, None, None))
        team = (home if ts == "home" else away) if ts else None
        row = {"settlement_id": sid, "revision": (prev["revision"] + 1) if prev else 1,
               "supersedes": prev["revision"] if prev else None, "revision_reason": reason if prev else (None if snap_ok else "NO_SNAPSHOT_AT_CAPTURE"),
               "game_id": gid, "game_date_et": gd, "tip_utc": d["tip_utc"], "home": home, "away": away, "kind": d["kind"],
               "market": mk, "player_id": pid or None, "player_name": names.get(pid) if pid else None, "team": team,
               "team_side": ts or None, "side": side, "line": d["line"], "provider": prov, "book": book, "price": d["price"],
               "price_other": d["price_other"], "decision_captured_at": d["captured_at"], "n_captures": len(rs),
               "quote_validation": json.dumps({"state": d["reliability"], "codes": json.loads(d["codes"] or "[]")}),
               "model": CHAMPION, "snapshot_id": model_fields, "snapshot_created_at": d.get("snapshot_created_at") if snap_ok else None,
               "projection": proj, "projection_scenario": scen, "p_model": p_model, "p_push": d["p_push"],
               "p_side": p_side, "p_novig_side": q, "closing_line": c["line"], "closing_price": c["price"],
               "closing_captured_at": c["captured_at"], "actual": actual, "outcome": oc, "result_source": src, "settled_at": now,
               "proj_error": (actual - proj) if (actual is not None and proj is not None and d["kind"] == "PLAYER") or
                             (actual is not None and proj is not None and mk in ("TOTAL", "TEAM_TOTAL")) else None,
               "brier": (p_side - y) ** 2 if (p_side is not None and y is not None) else None,
               "return_per_unit": (_dec(d["price"]) - 1 if oc == "WIN" else -1.0 if oc == "LOSS" else 0.0) if d["price"] is not None else None,
               "novig_diff": (p_side - q) if (p_side is not None and q is not None) else None}
        rows.append(row)
        out["revised" if prev else "added"] += 1
    with L:                                              # one transaction
        L.executemany(f"INSERT OR IGNORE INTO ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
                      [tuple(r[k] for k in COLS) for r in rows])
    out["total_rows"] = L.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
    out["settlements"] = L.execute("SELECT COUNT(*) FROM ledger_current").fetchone()[0]
    L.close(); E.close()
    if P is not None:
        P.close()
    return out


def _has_col(c, table, col):
    return any(r[1] == col for r in c.execute(f"PRAGMA table_info({table})"))


def metrics(D, seed: int = 7, n_boot: int = 1000) -> dict:
    """Per-market projection error from the ledger: one decision per (game, player/team side, market) = its first book
    quote, so several books or captures of the same prop never inflate the sample. MAE and bias with game-clustered
    bootstrap 95% intervals. Prospective only (quotes captured before tip)."""
    import numpy as np
    p = os.path.join(D, *LEDGER_DB)
    if not os.path.exists(p):
        return {}
    L = sqlite3.connect(f"file:{p}?mode=ro", uri=True); L.row_factory = sqlite3.Row
    first = {}
    for r in L.execute("SELECT * FROM ledger_current WHERE proj_error IS NOT NULL ORDER BY decision_captured_at"):
        k = (r["game_id"], r["player_id"] or r["team_side"] or "", r["market"])
        first.setdefault(k, (r["game_id"], r["proj_error"]))
    L.close()
    by = defaultdict(lambda: defaultdict(list))
    for (g, _, m), (gid, e) in first.items():
        by[m][gid].append(e)
    out = {}
    rng = np.random.default_rng(seed)
    for m, games in sorted(by.items()):
        allv = np.array([e for v in games.values() for e in v])
        res = {"n": int(len(allv)), "games": len(games), "mae": float(np.mean(np.abs(allv))), "bias": float(np.mean(allv)),
               "group": "PROSPECTIVE (pregame quotes)"}
        if len(games) >= 5:
            keys = list(games)
            mae, bias = [], []
            for _ in range(n_boot):
                pick = np.concatenate([games[keys[i]] for i in rng.integers(0, len(keys), len(keys))])
                mae.append(np.mean(np.abs(pick))); bias.append(np.mean(pick))
            res["mae_ci95"] = [float(np.percentile(mae, 2.5)), float(np.percentile(mae, 97.5))]
            res["bias_ci95"] = [float(np.percentile(bias, 2.5)), float(np.percentile(bias, 97.5))]
        out[m] = res
    return out
