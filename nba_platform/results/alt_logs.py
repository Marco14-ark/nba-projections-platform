"""Recent games from VERIFIED alternate sources into the model's game logs (V27).

Only observed facts are written:
  * per-player minutes and box stats from an ACCEPTED alternate box (verified provider + per-game gates);
  * starters from the provider's POST-GAME five (verified identical to the official five on every official game
    compared), required for BOTH teams;
  * INACTIVE = listed OUT in the official NBA injury report for that game at tip (official document).
Never written (left NULL): shot zones and on-court context (they need official play-by-play). The opportunity-rates
model reads only rows that carry them, so those rates keep their last official date; the minutes / rotation model
gets the recent games. A game is skipped when: a five is missing or incomplete, a starter has no played record, the
team minutes do not add up (240 + 25 per overtime, +-6 for whole-minute rounding), or the box is already official.
Rows carry source='<provider>'; an official box for the same game replaces them (live_forecast step 1)."""
from __future__ import annotations

import json
import os
import sqlite3

from ..core.timeutil import iso_duration_minutes

SOURCE_PREFIX = "verified:"


def _fives(D):
    p = os.path.join(D, "odds", "lineups.db")
    out = {}
    if not os.path.exists(p):
        return out
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        for gid, side, st, n, nu in c.execute("SELECT game_id, side, starters, n_starters, n_unidentified FROM obs WHERE phase='POSTGAME' ORDER BY observed_at"):
            s = json.loads(st)
            if n == 5 and nu == 0 and len(s) == 5:
                out.setdefault(gid, {})[side] = set(s)
    except sqlite3.Error:
        pass
    c.close()
    return out


def build_rows(game: dict, box: dict, fives: dict, out_ids: set[str]) -> tuple[list[dict] | None, str]:
    if box.get("_source", "NBA_OFFICIAL") == "NBA_OFFICIAL":
        return None, "official box (handled by the official path)"
    if set(fives) != {"home", "away"}:
        return None, "post-game five missing for a team"
    rows = []
    for side, key in (("home", "homeTeam"), ("away", "awayTeam")):
        t = box[key]
        tid = int(t["teamId"])
        players = {f"P{p['personId']}": p for p in t["players"]}
        if not fives[side] <= {pid for pid, p in players.items() if str(p.get("played")) == "1"}:
            return None, f"{side}: a reported starter has no played record"
        tot = 0.0
        for pid, p in players.items():
            pl = str(p.get("played"))
            if pl == "?":
                continue                                   # ambiguous record: not written
            st = p.get("statistics") or {}
            mins = (iso_duration_minutes(st.get("minutes")) or 0.0) if pl == "1" else 0.0
            tot += mins
            g = lambda k: st.get(k) if pl == "1" else None          # noqa: E731 - never 0 for a missing stat
            rows.append({"game_id": game["game_id"], "player_id": pid, "team_id": tid, "game_date_et": game["game_date_et"],
                         "started": int(pid in fives[side]), "played": int(pl == "1"), "minutes": mins,
                         "not_playing_reason": ("INACTIVE - official injury report OUT" if pid in out_ids else None) if pl != "1" else None,
                         "pts": g("points"), "reb": g("reboundsTotal"), "ast": g("assists"), "fg3m": g("threePointersMade"),
                         "fg3a": g("threePointersAttempted"), "fga": g("fieldGoalsAttempted"), "fgm": g("fieldGoalsMade"),
                         "fta": g("freeThrowsAttempted"), "ftm": g("freeThrowsMade"), "oreb": g("reboundsOffensive"),
                         "dreb": g("reboundsDefensive"), "tov": g("turnovers"), "stl": g("steals"), "blk": g("blocks"),
                         "pf": g("foulsPersonal"), "plus_minus": g("plusMinusPoints")})
        for pid in out_ids:                                # official OUT players the box does not list: inactive
            if pid not in players and pid.startswith("P") and pid in game.get("_roster_" + side, set()):
                rows.append({"game_id": game["game_id"], "player_id": pid, "team_id": tid, "game_date_et": game["game_date_et"],
                             "started": 0, "played": 0, "minutes": 0.0, "not_playing_reason": "INACTIVE - official injury report OUT"})
        if not any(abs(tot - (240.0 + 25 * k)) <= 6 for k in range(4)):     # regulation or 1-3 overtimes, whole minutes
            return None, f"{side}: team minutes {tot:.0f} do not add up"
    return rows, "ok"


def ingest(store, D: str, now_iso: str) -> dict:
    """Write verified recent games into this store (same call for the Champion and every shadow DB)."""
    from .finals import final_boxes
    fives = _fives(D)
    have_cols = {r[1] for r in store.q("PRAGMA table_info(player_game_logs)")}
    if "source" not in have_cols:
        store.x("ALTER TABLE player_game_logs ADD COLUMN source TEXT")      # NULL = official play-by-play / box
    official = {r[0] for r in store.q("SELECT DISTINCT game_id FROM player_game_logs WHERE source IS NULL")}
    done = {r[0] for r in store.q("SELECT DISTINCT game_id FROM player_game_logs WHERE source IS NOT NULL")}
    out = {"ingested": [], "skipped": {}, "fields_added": []}
    boxes = final_boxes(D)
    # V29: a verified game already written whose box later gained fields (FTA backfill): fill only NULL fields
    for gid in sorted(done):
        box = boxes.get(gid)
        if not box or box.get("_source", "NBA_OFFICIAL") == "NBA_OFFICIAL":
            continue
        if not store.q("SELECT 1 FROM player_game_logs WHERE game_id=? AND played=1 AND fta IS NULL", (gid,)):
            continue
        n = 0
        for key in ("homeTeam", "awayTeam"):
            for p in box[key]["players"]:
                st = p.get("statistics") or {}
                if str(p.get("played")) != "1" or st.get("freeThrowsAttempted") is None:
                    continue
                vals = [st.get(k) for k in ("freeThrowsAttempted", "freeThrowsMade", "turnovers", "reboundsOffensive", "reboundsDefensive",
                                            "steals", "blocks", "foulsPersonal", "plusMinusPoints")]
                store.x("""UPDATE player_game_logs SET fta=COALESCE(fta,?), ftm=COALESCE(ftm,?), tov=COALESCE(tov,?), oreb=COALESCE(oreb,?),
                           dreb=COALESCE(dreb,?), stl=COALESCE(stl,?), blk=COALESCE(blk,?), pf=COALESCE(pf,?), plus_minus=COALESCE(plus_minus,?)
                           WHERE game_id=? AND player_id=? AND source IS NOT NULL""", (*vals, gid, f"P{p['personId']}"))
                n += 1
        if n:
            out["fields_added"].append(gid)
    for gid, box in boxes.items():
        if gid in official or gid in done or box.get("_source", "NBA_OFFICIAL") == "NBA_OFFICIAL":
            continue
        g = store.q("SELECT * FROM games WHERE game_id=?", (gid,))
        if not g:
            # a shadow DB created recently may not hold the game: take it from the Champion DB, so every stack gets the
            # SAME recent games (pairwise comparisons stay on equal data)
            cp = os.path.join(D, "live", "prospective.db")
            if os.path.exists(cp):
                c_ = sqlite3.connect(f"file:{cp}?mode=ro", uri=True); c_.row_factory = sqlite3.Row
                row = c_.execute("SELECT * FROM games WHERE game_id=?", (gid,)).fetchone()
                c_.close()
                if row is not None:
                    store.upsert_game({k: row[k] for k in row.keys()})
                    g = store.q("SELECT * FROM games WHERE game_id=?", (gid,))
        if not g:
            out["skipped"][gid] = "game unknown to the schedule"
            continue
        if g[0]["tip_utc"] >= now_iso:
            continue
        game = dict(g[0])
        outs = {r[0] for r in store.q("""SELECT player_id FROM injury_status WHERE game_id=? AND origin='OFFICIAL' AND status='OUT'
                                         AND observed_at <= ? GROUP BY player_id""", (gid, game["tip_utc"]))}
        from ..roster.sync import roster_on
        for side in ("home", "away"):
            game["_roster_" + side] = set(roster_on(store, game[f"{side}_team_id"], game["game_date_et"]))
        rows, why = build_rows(game, box, fives.get(gid, {}), outs)
        if rows is None:
            out["skipped"][gid] = why
            continue
        hs, as_ = int(box["homeTeam"]["score"]), int(box["awayTeam"]["score"])
        store.upsert_game({**{k: game[k] for k in ("game_id", "season", "game_date_et", "tip_utc", "home_team_id", "away_team_id")},
                           "status": 3, "home_score": hs, "away_score": as_})
        for r in rows:
            store.upsert_log(r)
            store.x("UPDATE player_game_logs SET source=? WHERE game_id=? AND player_id=?", (SOURCE_PREFIX + box["_source"], gid, r["player_id"]))
        out["ingested"].append(gid)
    store.commit()
    return out
