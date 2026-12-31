"""Append-only odds history (SQLite). Rows are never updated or deleted: a quote row is written when
it first appears or when its line/price/availability changes; a 'withdrawn' row (available=0, price NULL)
is written when a previously offered quote disappears from a successful fetch of the same event.
The state at any time t is the latest row per key with captured_at <= t (exact closing lines / CLV)."""
from __future__ import annotations
import json
import sqlite3
import uuid
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_fetches (
  fetch_id TEXT PRIMARY KEY, provider TEXT NOT NULL, endpoint TEXT, requested_at TEXT NOT NULL,
  http_status INTEGER, ok INTEGER NOT NULL, error TEXT, cost_units INTEGER NOT NULL DEFAULT 0,
  n_events INTEGER, n_quotes INTEGER, n_changes INTEGER, raw_sha256 TEXT, headers TEXT, synthetic INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS odds_events (
  fetch_id TEXT NOT NULL, provider TEXT NOT NULL, provider_event_id TEXT NOT NULL, home_name TEXT, away_name TEXT,
  commence_utc TEXT, game_id TEXT, match_status TEXT NOT NULL, PRIMARY KEY (fetch_id, provider_event_id));
CREATE TABLE IF NOT EXISTS odds_quotes (
  fetch_id TEXT NOT NULL, captured_at TEXT NOT NULL, provider TEXT NOT NULL, book TEXT NOT NULL,
  provider_event_id TEXT NOT NULL, game_id TEXT, kind TEXT NOT NULL, market TEXT NOT NULL, team_side TEXT,
  player_key TEXT, player_id TEXT, player_name TEXT, side TEXT NOT NULL, line REAL, price INTEGER,
  available INTEGER NOT NULL, book_updated_at TEXT, match_status TEXT NOT NULL, notes TEXT);
CREATE TABLE IF NOT EXISTS odds_checks (
  fetch_id TEXT NOT NULL, provider TEXT NOT NULL, provider_event_id TEXT NOT NULL, market TEXT NOT NULL, checked_at TEXT NOT NULL,
  PRIMARY KEY (fetch_id, provider_event_id, market));
CREATE TRIGGER IF NOT EXISTS trg_oc_upd BEFORE UPDATE ON odds_checks BEGIN SELECT RAISE(ABORT,'odds_checks are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_oc_del BEFORE DELETE ON odds_checks BEGIN SELECT RAISE(ABORT,'odds_checks are append-only'); END;
CREATE INDEX IF NOT EXISTS ix_oq_game ON odds_quotes(game_id, captured_at);
CREATE INDEX IF NOT EXISTS ix_oq_key ON odds_quotes(provider, book, provider_event_id, market, player_key, side);
CREATE TRIGGER IF NOT EXISTS trg_oq_upd BEFORE UPDATE ON odds_quotes BEGIN SELECT RAISE(ABORT,'odds_quotes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_oq_del BEFORE DELETE ON odds_quotes BEGIN SELECT RAISE(ABORT,'odds_quotes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_of_upd BEFORE UPDATE ON odds_fetches BEGIN SELECT RAISE(ABORT,'odds_fetches are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_of_del BEFORE DELETE ON odds_fetches BEGIN SELECT RAISE(ABORT,'odds_fetches are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_oe_upd BEFORE UPDATE ON odds_events BEGIN SELECT RAISE(ABORT,'odds_events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_oe_del BEFORE DELETE ON odds_events BEGIN SELECT RAISE(ABORT,'odds_events are append-only'); END;
"""

KEY = ("provider", "book", "provider_event_id", "kind", "market", "team_side", "player_key", "side")


class OddsStore:
    def __init__(self, path: str = ":memory:"):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)

    def q(self, sql, args=()):
        return self.c.execute(sql, args).fetchall()

    def current(self, provider: str | None = None, game_id: str | None = None, at: str | None = None,
                before: str | None = None) -> list[dict]:
        """Latest row per quote key as of time `at` (inclusive) or strictly `before` an instant (pregame use:
        before=tip so nothing captured at or after the start can leak in); withdrawn quotes are excluded."""
        w, a = ["1=1"], []
        if provider:
            w.append("provider=?"); a.append(provider)
        if game_id:
            w.append("game_id=?"); a.append(game_id)
        if at:
            w.append("captured_at<=?"); a.append(at)
        if before:
            w.append("captured_at<?"); a.append(before)
        rows = self.q(f"""SELECT * FROM odds_quotes WHERE {' AND '.join(w)} ORDER BY captured_at, rowid""", a)
        last = {}
        for r in rows:
            last[tuple(r[k] for k in KEY)] = dict(r)
        return [r for r in last.values() if r["available"]]

    def record(self, res, matched: list[dict], events: list[dict], synthetic: bool = False) -> dict:
        """res: providers.FetchResult. matched: dict rows (quote fields + game_id, player_id, match_status).
        events: [{provider_event_id, home_name, away_name, commence_utc, game_id, match_status}]"""
        fid = f"{res.provider}:{res.requested_at}:{uuid.uuid4().hex[:8]}"
        n_changes = 0
        if res.ok:
            prev = {}
            for r in self.q("SELECT * FROM odds_quotes WHERE provider=? ORDER BY captured_at, rowid", (res.provider,)):
                prev[tuple(r[k] for k in KEY)] = dict(r)
            seen_events = {e["provider_event_id"] for e in events}
            # a quote is "withdrawn" only if this fetch looked at that same event AND market (a game-lines-only
            # fetch must not withdraw props captured earlier for the same event)
            seen_markets = {(m["provider_event_id"], m["market"]) for m in matched} | set(getattr(res, "markets_checked", ()) or ())
            now_keys = set()
            for m in matched:
                k = tuple(m.get(x) or ("" if x in ("team_side", "player_key") else None) for x in KEY)
                m["team_side"] = m.get("team_side") or ""
                m["player_key"] = m.get("player_key") or ""
                now_keys.add(k)
                p = prev.get(k)
                if p and p["available"] and p["line"] == m["line"] and p["price"] == m["price"] \
                        and bool(p["available"]) == bool(m.get("available", True)) and p["game_id"] == m.get("game_id"):
                    continue
                self._ins(fid, res.requested_at, m)
                n_changes += 1
            for k, p in prev.items():
                if p["available"] and p["provider_event_id"] in seen_events and k not in now_keys \
                        and (p["provider_event_id"], p["market"]) in seen_markets:
                    self._ins(fid, res.requested_at, {**p, "price": None, "available": 0, "notes": json.dumps(["WITHDRAWN"])})
                    n_changes += 1
            # V32: every (event, market) this successful fetch looked at, so an unchanged line can be shown as
            # re-verified at this time (quotes are only appended when they change)
            for eid, mk in set(getattr(res, "markets_checked", ()) or ()):
                self.c.execute("INSERT OR IGNORE INTO odds_checks VALUES (?,?,?,?,?)", (fid, res.provider, str(eid), mk, res.requested_at))
            for e in events:
                self.c.execute("INSERT OR IGNORE INTO odds_events VALUES (?,?,?,?,?,?,?,?)",
                               (fid, res.provider, e["provider_event_id"], e.get("home_name"), e.get("away_name"),
                                e.get("commence_utc"), e.get("game_id"), e.get("match_status", "UNMATCHED")))
        self.c.execute("INSERT INTO odds_fetches VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (fid, res.provider, res.endpoint, res.requested_at, res.http_status, int(res.ok), res.error,
                        res.cost_units, res.n_events, len(matched), n_changes, res.raw_sha256,
                        json.dumps(res.headers or {}), int(synthetic)))
        self.c.commit()
        return {"fetch_id": fid, "n_quotes": len(matched), "n_changes": n_changes}

    def _ins(self, fid, ts, m):
        notes = m.get("notes")
        if isinstance(notes, list):
            notes = json.dumps(notes)
        self.c.execute("""INSERT INTO odds_quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (fid, ts, m["provider"], m["book"], m["provider_event_id"], m.get("game_id"), m["kind"],
                        m["market"], m.get("team_side") or "", m.get("player_key") or "", m.get("player_id"),
                        m.get("player_name"), m["side"], m.get("line"), m.get("price"),
                        int(bool(m.get("available", True))), m.get("book_updated_at"),
                        m.get("match_status", "UNMATCHED"), notes))

    def last_checked(self, provider: str, provider_event_id: str, market: str, before: str | None = None) -> str | None:
        """Latest successful check of this event and market (V32), optionally strictly before an instant."""
        sql = "SELECT MAX(checked_at) FROM odds_checks WHERE provider=? AND provider_event_id=? AND market=?"
        a = [provider, str(provider_event_id), market]
        if before:
            sql += " AND checked_at<?"
            a.append(before)
        return self.c.execute(sql, a).fetchone()[0]

    def usage(self, provider: str, month: str, day: str | None = None) -> int:
        sql = "SELECT COALESCE(SUM(cost_units),0) FROM odds_fetches WHERE provider=? AND synthetic=0 AND substr(requested_at,1,7)=?"
        a = [provider, month]
        if day:
            sql += " AND substr(requested_at,1,10)=?"
            a.append(day)
        return int(self.c.execute(sql, a).fetchone()[0])

    def usage_between(self, provider: str, start_iso: str, end_iso: str, odds_only: bool = False) -> int:
        """Units spent in [start, end) (V32: the ET game day). odds_only leaves out the nightly results call, which is
        paid from its own reserve."""
        return int(self.c.execute("SELECT COALESCE(SUM(cost_units),0) FROM odds_fetches WHERE provider=? AND synthetic=0 "
                                  "AND requested_at>=? AND requested_at<?" + (" AND COALESCE(endpoint,'') != 'v4/scores'" if odds_only else ""),
                                  (provider, start_iso, end_iso)).fetchone()[0])

    def game_lines_between(self, provider: str, start_iso: str, end_iso: str) -> bool:
        """Whether a game-lines call that returned events already happened in [start, end)."""
        return bool(self.c.execute("SELECT 1 FROM odds_fetches WHERE provider=? AND synthetic=0 AND ok=1 AND COALESCE(n_events,0)>0 "
                                   "AND headers LIKE '%\"game_lines\"%' AND requested_at>=? AND requested_at<? LIMIT 1",
                                   (provider, start_iso, end_iso)).fetchone())

    def _calls_since(self, provider: str, since_iso: str):
        for (h,) in self.c.execute("SELECT headers FROM odds_fetches WHERE provider=? AND synthetic=0 AND requested_at>=?", (provider, since_iso)):
            try:
                for x in (json.loads(h or "{}") or {}).get("calls") or []:
                    yield x
            except (ValueError, AttributeError):
                continue

    def event_spend(self, provider: str, provider_event_id: str, since_iso: str = "2026-01-01") -> int:
        """Credits the provider reported for player-market calls on this event (V37 per-game budget)."""
        return sum(int(x.get("cost") or 0) for x in self._calls_since(provider, since_iso)
                   if x.get("type") == "props" and str(x.get("event")) == str(provider_event_id))

    def props_spend_since(self, provider: str, since_iso: str) -> int:
        return sum(int(x.get("cost") or 0) for x in self._calls_since(provider, since_iso) if x.get("type") == "props")

    def captured_since(self, provider: str, provider_event_id: str, market: str, since_iso: str) -> bool:
        """Whether a check made since an instant left a line posted for this event and market (an unchanged line is not stored
        again, and a withdrawn one is stored as unavailable)."""
        t = self.last_checked(provider, provider_event_id, market)
        return bool(t and t >= since_iso) and bool(self.c.execute(
            """SELECT 1 FROM (SELECT available, ROW_NUMBER() OVER (PARTITION BY book, team_side, player_key, side ORDER BY captured_at DESC, rowid DESC) n
               FROM odds_quotes WHERE provider=? AND provider_event_id=? AND market=?) WHERE n=1 AND available=1 LIMIT 1""",
            (provider, str(provider_event_id), market)).fetchone())

    def last_remaining(self, provider: str, since_iso: str = "") -> int | None:
        """The provider's own remaining-credits counter from the latest call that reported it."""
        for (h,) in self.c.execute("SELECT headers FROM odds_fetches WHERE provider=? AND synthetic=0 AND requested_at>=? ORDER BY requested_at DESC LIMIT 20", (provider, since_iso)):
            try:
                v = (json.loads(h or "{}") or {}).get("x-requests-remaining")
            except (ValueError, AttributeError):
                v = None
            if v is not None and str(v).isdigit():
                return int(v)
        return None

    def usage_since(self, provider: str, since_iso: str) -> int:
        """Units spent since an instant (rolling windows, e.g. SportsGameOdds' 30 days from first use)."""
        return int(self.c.execute("SELECT COALESCE(SUM(cost_units),0) FROM odds_fetches WHERE provider=? AND synthetic=0 "
                                  "AND requested_at>=?", (provider, since_iso)).fetchone()[0])

    def last_ok_fetch_before(self, provider: str, t_iso: str, provider_event_id: str | None = None) -> dict | None:
        """Most recent successful fetch strictly before t (optionally one that returned this event)."""
        if provider_event_id:
            r = self.q("""SELECT f.* FROM odds_fetches f JOIN odds_events e ON e.fetch_id=f.fetch_id
                         WHERE f.provider=? AND f.ok=1 AND f.synthetic=0 AND f.requested_at<? AND e.provider_event_id=?
                         ORDER BY f.requested_at DESC LIMIT 1""", (provider, t_iso, provider_event_id))
        else:
            r = self.q("SELECT * FROM odds_fetches WHERE provider=? AND ok=1 AND synthetic=0 AND requested_at<? "
                       "ORDER BY requested_at DESC LIMIT 1", (provider, t_iso))
        return dict(r[0]) if r else None

    def last_fetch(self, provider: str, game_lines: bool = False) -> dict | None:
        # the daily results call (v4/scores) is not an odds capture: it must not delay the odds schedule.
        # game_lines=True: only fetches that actually returned game lines (a props-only call or an empty result, e.g. a
        # commence window that missed the event, must not postpone the next game-lines capture) (V22)
        sql = ("SELECT * FROM odds_fetches WHERE provider=? AND synthetic=0 AND COALESCE(endpoint,'') != 'v4/scores'"
               + (" AND COALESCE(n_events,0) > 0 AND headers LIKE '%\"game_lines\"%'" if game_lines else "")
               + " ORDER BY requested_at DESC LIMIT 1")
        r = self.q(sql, (provider,))
        return dict(r[0]) if r else None
