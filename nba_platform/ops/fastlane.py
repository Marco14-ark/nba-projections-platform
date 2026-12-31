"""V59 pregame fast lane: pure functions (no network, no model). See scripts/ci/fastlane.py.

The lane freezes the T-10 snapshots in its own job, so a normal cycle can neither delay nor cancel them. What it adds to the
databases travels as a DELTA (only new rows) that every normal cycle merges; what it publishes is an OVERLAY of the games it
evaluated on top of the current public site. Both operations are idempotent and never change or delete an existing row."""
from __future__ import annotations

import copy
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

LEAD_MIN = 12            # inputs are captured this long before tip (the T-15 window is open)
PREP_MIN = 19            # databases are downloaded and unpacked this long before tip: after the T-28 cycle saved its snapshots
                         # (T-22), so an unchanged game reuses them instead of simulating again
LATEST_MIN = 3           # a late start still runs until this long before tip
GROUP_MIN = 4            # games tipping within this of the first one are frozen together
KEYED = ("players", "injury_report_coverage", "lineup_snapshots", "forecast_snapshots", "minutes_forecasts", "prop_forecasts",
         "game_market_forecasts", "forecast_publications", "prop_distributions", "game_distributions", "job_runs", "evals")
CONTENT = {"injury_status": ("obs_id", ("player_id", "game_id", "status", "origin", "source", "report_ts", "observed_at"))}


def utc(s: str) -> datetime:
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def next_group(games: list[dict], now: datetime, done: set[str]) -> tuple[datetime, list[str]] | None:
    """(first tip, game ids) of the next games whose T-10 evaluation is still possible and not done."""
    c = sorted((utc(g["tip_utc"]), g["game_id"]) for g in games if g.get("status") in (None, "SCHEDULED", "PREGAME", 1)
               and g["game_id"] not in done and utc(g["tip_utc"]) - now > timedelta(minutes=LATEST_MIN))
    if not c:
        return None
    first = c[0][0]
    return first, [gid for t, gid in c if t - first <= timedelta(minutes=GROUP_MIN)]


# ------------------------------------------------------------------ database delta
def _tables(c) -> set[str]:
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _cols(c, t) -> list[str]:
    return [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]


def marks(path: str) -> dict:
    """largest rowid of every delta table, taken before the lane writes"""
    c = sqlite3.connect(path)
    m = {t: c.execute(f'SELECT COALESCE(MAX(rowid),0) FROM "{t}"').fetchone()[0] for t in (*KEYED, *CONTENT) if t in _tables(c)}
    c.close()
    return m


def make_delta(path: str, before: dict) -> dict:
    c = sqlite3.connect(path)
    out = {}
    for t in (*KEYED, *CONTENT):
        if t not in _tables(c):
            continue
        skip = CONTENT[t][0] if t in CONTENT else None
        cols = [x for x in _cols(c, t) if x != skip]
        q = ",".join(f'"{x}"' for x in cols)
        rows = [list(r) for r in c.execute(f'SELECT {q} FROM "{t}" WHERE rowid > ?', (before.get(t, 0),))]
        if rows:
            out[t] = {"cols": cols, "rows": rows}
    new = {r[0] for r in (out.get("forecast_snapshots") or {"rows": []})["rows"]}
    if new:
        q = ",".join("?" * len(new))
        out["_superseded"] = [list(r) for r in c.execute(f"SELECT snapshot_id, superseded_by FROM forecast_snapshots WHERE superseded_by IN ({q})", tuple(new))]
    c.close()
    return out


def merge_delta(path: str, delta: dict) -> dict:
    """adds the rows a database does not have yet; existing rows always win"""
    c = sqlite3.connect(path)
    n, have = {}, _tables(c)
    with c:
        for t, d in delta.items():
            if t.startswith("_") or t not in have:
                continue
            cols = [x for x in d["cols"] if x in _cols(c, t)]
            ix = [d["cols"].index(x) for x in cols]
            q, v = ",".join(f'"{x}"' for x in cols), ",".join("?" * len(cols))
            before = c.total_changes
            for r in d["rows"]:
                vals = [r[i] for i in ix]
                if t in CONTENT:
                    k = [x for x in CONTENT[t][1] if x in cols]
                    kv = [vals[cols.index(x)] for x in k]
                    if c.execute(f'SELECT 1 FROM "{t}" WHERE ' + " AND ".join(f'"{x}" IS ?' for x in k), kv).fetchone():
                        continue
                c.execute(f'INSERT OR IGNORE INTO "{t}" ({q}) VALUES ({v})', vals)
            n[t] = c.total_changes - before
        for old, new in delta.get("_superseded") or []:
            c.execute("UPDATE forecast_snapshots SET superseded_by=? WHERE snapshot_id=? AND superseded_by IS NULL", (new, old))
    c.close()
    return {k: v for k, v in n.items() if v}


# ------------------------------------------------------------------ public site overlay
def _load(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump(x, p):
    with open(p, "w") as f:
        json.dump(x, f, separators=(",", ":"))


def evaluated_at(forecast: dict | None) -> str:
    """last time the model evaluated the game: the snapshot, or a later re-check that found nothing new"""
    f = forecast or {}
    return max(f.get("created_at") or "", (f.get("revalidated") or {}).get("at") or "")


def cut(view: str, gid: str) -> dict | None:
    """everything a (single-group) export says about one game"""
    game = _load(os.path.join(view, "games", f"{gid}.json"))
    entry = next((g for g in (_load(os.path.join(view, "slate.json")) or {"games": []})["games"] if g["game_id"] == gid), None)
    if not game or not entry or not entry.get("forecast"):
        return None
    opp = [o for o in (_load(os.path.join(view, "opportunities.json")) or {}).get("rows", []) if o.get("game_id") == gid]
    ups = {}
    for tri in (game["home"]["tri"], game["away"]["tri"]):
        for pid, p in (_load(os.path.join(view, "players", f"{tri}.json")) or {}).items():
            u = [x for x in p.get("upcoming") or [] if x.get("game_id") == gid]
            if u:
                ups.setdefault(tri, {})[pid] = u
    return {"game_id": gid, "game": game, "slate": entry, "opportunities": opp, "upcoming": ups}


def overlay(site: str, piece: dict) -> bool:
    """put one game's newer evaluation on a site directory; False when the site already has it or something newer"""
    gid, gp = piece["game_id"], os.path.join(site, "games", f"{piece['game_id']}.json")
    cur, slate = _load(gp), _load(os.path.join(site, "slate.json"))
    entry = next((g for g in (slate or {"games": []})["games"] if g["game_id"] == gid), None)
    if entry is None or evaluated_at(piece["slate"]["forecast"]) <= evaluated_at(entry.get("forecast")):
        return False
    if entry.get("status") not in (None, "SCHEDULED"):       # the site already shows the game as started: its own page stands
        return False
    new = copy.deepcopy(piece["game"])
    have = {e.get("stack") for e in new.get("experimental") or []}          # comparisons with models the lane does not run
    new["experimental"] = (new.get("experimental") or []) + [e for e in (cur or {}).get("experimental") or [] if e.get("stack") and e["stack"] not in have]
    _dump(new, gp)
    entry["forecast"] = piece["slate"]["forecast"]
    _dump(slate, os.path.join(site, "slate.json"))
    op = os.path.join(site, "opportunities.json")
    o = _load(op)
    if o is not None:
        o["rows"] = [x for x in o.get("rows", []) if x.get("game_id") != gid] + piece["opportunities"]
        o["n_total"] = len(o["rows"])
        _dump(o, op)
    for tri, players in piece["upcoming"].items():
        fp = os.path.join(site, "players", f"{tri}.json")
        f = _load(fp)
        if f is None:
            continue
        for pid, u in players.items():
            if pid in f:
                f[pid]["upcoming"] = sorted([x for x in f[pid].get("upcoming") or [] if x.get("game_id") != gid] + u, key=lambda x: (x.get("date_et") or "", x["game_id"]))
        _dump(f, fp)
    dp = os.path.join(site, "display.json")
    d = _load(dp)
    disp = (piece["slate"]["forecast"].get("display") or {}).get("model")
    if d is not None and disp:
        d.setdefault("games", {})[gid] = {"model": disp}
        _dump(d, dp)
    return True


def t10_summary(rows: list[dict], now: datetime) -> dict:
    """one line per game: published before tip, evaluated but published late, or lost. Only measured times count."""
    best = {}
    for r in rows:
        k = r["game_id"]
        if k not in best or (r.get("live_at") or "9") < (best[k].get("live_at") or "9"):
            best[k] = r
    out = []
    for r in sorted(best.values(), key=lambda x: x["tip_utc"], reverse=True):
        live = r.get("live_at")
        state = "ON_TIME" if live and utc(live) < utc(r["tip_utc"]) else "PENDING" if utc(r["tip_utc"]) > now else "LATE" if live else "LOST"
        out.append({**{k: r.get(k) for k in ("game_id", "tip_utc", "captured_at", "evaluated_at", "result", "pushed_at", "live_at", "error")}, "state": state,
                    "margin_min": round((utc(r["tip_utc"]) - utc(live)).total_seconds() / 60, 1) if live else None})
    n = {s: sum(1 for x in out if x["state"] == s) for s in ("ON_TIME", "LATE", "LOST", "PENDING")}
    return {"updated_at": now.isoformat(timespec="seconds"), "counts": n, "games": out[:120]}
