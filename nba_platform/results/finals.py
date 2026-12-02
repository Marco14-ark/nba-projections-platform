"""Every final box the platform may settle with: OFFICIAL NBA boxes (archive) first, then alternate boxes that
scripts/results_cycle.py ACCEPTED (provider verified against official boxes + per-game consistency checks).
Each box carries `_source`: 'NBA_OFFICIAL' or the provider name. An official box always replaces an alternate one."""
from __future__ import annotations

import gzip
import json
import os
import sqlite3

SOURCE_TEXT = {"NBA_OFFICIAL": "NBA official box score",
               "highlightly": "Highlightly API box score (verified against official NBA boxes)",
               "dunkapi": "DunkAPI box score (verified against official NBA boxes)"}


def final_boxes(data_dir: str) -> dict[str, dict]:
    out = {}
    arch = os.path.join(data_dir, "s2627", "nba_2026_27_pbp_box.jsonl.gz")
    if os.path.exists(arch):
        with gzip.open(arch, "rt") as f:
            for line in f:
                if line.strip():
                    b = json.loads(line)["box"]
                    if int(b.get("gameStatus", 0)) == 3:
                        out[b["gameId"]] = {**b, "_source": "NBA_OFFICIAL"}
    adb = os.path.join(data_dir, "odds", "alt_results.db")
    if os.path.exists(adb):
        c = sqlite3.connect(f"file:{adb}?mode=ro", uri=True)
        try:
            for gid, box in c.execute("SELECT game_id, box FROM alt_boxes"):
                if gid not in out:
                    out[gid] = json.loads(box)
        except sqlite3.OperationalError:
            pass
        try:
            # V29: fields missing from an accepted box, re-fetched with every verified field identical (results_cycle
            # backfill); only fills fields the box does not have, never overwrites one
            for gid, fields, added in c.execute("SELECT game_id, fields, added_at FROM alt_box_supplements"):
                b = out.get(gid)
                if b is None or b.get("_source", "NBA_OFFICIAL") == "NBA_OFFICIAL":
                    continue
                f = json.loads(fields)
                for k in ("homeTeam", "awayTeam"):
                    for pl in b[k]["players"]:
                        for bk, v in (f.get(f"P{pl['personId']}") or {}).items():
                            st = pl.setdefault("statistics", {})
                            if st.get(bk) is None:
                                st[bk] = v
                b["_supplemented_at"] = added
        except sqlite3.OperationalError:
            pass
        c.close()
    return out


def source_text(box: dict) -> str:
    return SOURCE_TEXT.get(box.get("_source") or "NBA_OFFICIAL", str(box.get("_source")))


def final_scores(data_dir: str, boxes: dict | None = None) -> dict[str, dict]:
    """Final TEAM scores: from every final box (official or accepted alternate), plus The Odds API scores for games
    without any box (game markets only). A score source that failed its check against official boxes is ignored.
    -> {game_id: {'home': int, 'away': int, 'source': str, 'has_box': bool}}"""
    boxes = final_boxes(data_dir) if boxes is None else boxes
    out = {gid: {"home": int(b["homeTeam"]["score"]), "away": int(b["awayTeam"]["score"]), "source": source_text(b), "has_box": True}
           for gid, b in boxes.items()}
    sp = os.path.join(data_dir, "odds", "scores.db")
    if os.path.exists(sp):
        c = sqlite3.connect(f"file:{sp}?mode=ro", uri=True)
        try:
            n, ok = c.execute("SELECT COUNT(*), COALESCE(SUM(exact),0) FROM score_checks").fetchone()
            if ok >= n:                                   # no disagreement with any official box
                for gid, h, a in c.execute("SELECT game_id, home_pts, away_pts FROM final_scores"):
                    out.setdefault(gid, {"home": int(h), "away": int(a), "source": SCORE_SOURCE_TEXT, "has_box": False})
        except sqlite3.OperationalError:
            pass
        c.close()
    return out


SCORE_SOURCE_TEXT = "The Odds API final score (team totals only; player stats pending)"
