"""V22 permanent settlement ledger: idempotency, revisions, push/void/DNP/pending, post-tip quotes, captures, crash safety."""
import json, os, sqlite3

import pytest

from nba_platform.results import ledger as LG

TIP = "2026-11-29T23:00:00+00:00"


def _evals(D, rows):
    os.makedirs(os.path.join(D, "odds"), exist_ok=True)
    E = sqlite3.connect(os.path.join(D, "odds", "pregame_evals.db"))
    E.execute("""CREATE TABLE evals (game_id TEXT, tip_utc TEXT, provider TEXT, book TEXT, kind TEXT, market TEXT, team_side TEXT,
                 player_id TEXT, side TEXT, line REAL, price INTEGER, price_other INTEGER, captured_at TEXT, snapshot_id TEXT,
                 snapshot_created_at TEXT, p_model REAL, p_push REAL, p_model_other REAL, reliability TEXT, codes TEXT, recorded_at TEXT)""")
    for r in rows:
        base = {"game_id": "G1", "tip_utc": TIP, "provider": "the_odds_api", "book": "fanduel", "kind": "PLAYER", "market": "PTS",
                "team_side": "", "player_id": "P1", "side": "over", "line": 20.5, "price": -110, "price_other": -110,
                "captured_at": "2026-11-29T21:00:00+00:00", "snapshot_id": "S1", "snapshot_created_at": "2026-11-29T19:00:00+00:00", "p_model": 0.55,
                "p_push": 0.0, "p_model_other": 0.45, "reliability": "VALID", "codes": "[]", "recorded_at": "x"}
        base.update(r)
        E.execute(f"INSERT INTO evals ({','.join(base)}) VALUES ({','.join('?' * len(base))})", tuple(base.values()))
    E.commit(); E.close()


def _box(pts=None, played="1", source="NBA_OFFICIAL", present=True):
    pl = [{"personId": 1, "played": played, "statistics": {"points": pts, "reboundsTotal": 5, "assists": 3}}] if present else []
    return {"G1": {"_source": source, "homeTeam": {"score": 110, "players": pl}, "awayTeam": {"score": 100, "players": []}}}


def _scores():
    return {"G1": {"home": 110, "away": 100, "source": "NBA official box score", "has_box": True}}


def _rows(D):
    c = sqlite3.connect(os.path.join(D, *LG.LEDGER_DB)); c.row_factory = sqlite3.Row
    return [dict(r) for r in c.execute("SELECT * FROM ledger ORDER BY settlement_id, revision")]


def test_win_then_idempotent_rerun(tmp_path):
    D = str(tmp_path); _evals(D, [{}])
    assert LG.update(D, boxes=_box(25), scores=_scores())["added"] == 1
    r = LG.update(D, boxes=_box(25), scores=_scores())
    assert r["added"] == 0 and r["revised"] == 0 and len(_rows(D)) == 1          # no duplicates on retry
    row = _rows(D)[0]
    assert row["outcome"] == "WIN" and row["actual"] == 25 and row["return_per_unit"] == pytest.approx(100 / 110)
    assert row["brier"] == pytest.approx((0.55 - 1) ** 2) and row["p_novig_side"] == pytest.approx(0.5)


def test_push_void_dnp_and_missing_box(tmp_path):
    D = str(tmp_path); _evals(D, [{"line": 20.0}])
    LG.update(D, boxes=_box(20), scores=_scores())
    assert _rows(D)[0]["outcome"] == "PUSH" and _rows(D)[0]["return_per_unit"] == 0.0
    D2 = str(tmp_path / "b"); _evals(D2, [{}])
    LG.update(D2, boxes=_box(None, played="0"), scores=_scores())
    assert _rows(D2)[0]["outcome"] == "VOID"                                     # official box proves DNP: no action
    D3 = str(tmp_path / "c"); _evals(D3, [{}])
    out = LG.update(D3, boxes=_box(None, source="highlightly", present=False), scores=_scores())
    assert out["pending"] == 1 and _rows(D3) == []                               # absent from alternate box: PENDING, not DNP
    out = LG.update(D3, boxes={}, scores={})
    assert out["pending"] == 1 and _rows(D3) == []                               # no box at all: PENDING
    out = LG.update(D3, boxes=_box(None, played="?"), scores=_scores())
    assert out["pending"] == 1                                                   # ambiguous 0-minute record: PENDING


def test_incomplete_box_field_is_never_zero(tmp_path):
    D = str(tmp_path); _evals(D, [{}])
    assert LG.update(D, boxes=_box(None), scores=_scores())["pending"] == 1      # points missing -> not graded as 0


def test_post_tip_capture_never_settled_and_first_capture_decides(tmp_path):
    D = str(tmp_path)
    _evals(D, [{"captured_at": "2026-11-29T20:00:00+00:00", "line": 19.5, "price": -120},
               {"captured_at": "2026-11-29T22:30:00+00:00", "line": 21.5, "price": 105},
               {"captured_at": "2026-11-29T23:05:00+00:00", "line": 30.5}])           # after tip
    out = LG.update(D, boxes=_box(21), scores=_scores())
    r = _rows(D)
    assert out["skipped_post_tip"] == 1 and len(r) == 1                          # several captures = one observation
    assert r[0]["line"] == 19.5 and r[0]["n_captures"] == 2 and r[0]["closing_line"] == 21.5


def test_corrected_result_appends_linked_revision(tmp_path):
    D = str(tmp_path); _evals(D, [{}])
    LG.update(D, boxes=_box(19, source="highlightly"), scores=_scores())
    out = LG.update(D, boxes=_box(23), scores=_scores())                         # official box corrects the stat
    r = _rows(D)
    assert out["revised"] == 1 and [x["revision"] for x in r] == [1, 2]
    assert r[0]["outcome"] == "LOSS" and r[1]["outcome"] == "WIN" and r[1]["supersedes"] == 1
    c = sqlite3.connect(os.path.join(D, *LG.LEDGER_DB))
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("UPDATE ledger SET outcome='WIN'")                             # history is immutable
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM ledger")


def test_game_markets_from_score(tmp_path):
    D = str(tmp_path)
    _evals(D, [{"kind": "GAME", "market": "SPREAD", "player_id": "", "side": "home", "line": -10.0},
               {"kind": "GAME", "market": "TOTAL", "player_id": "", "side": "under", "line": 215.5},
               {"kind": "GAME", "market": "ML", "player_id": "", "side": "away", "line": None},
               {"kind": "GAME", "market": "TEAM_TOTAL", "player_id": "", "team_side": "away", "side": "over", "line": 99.5}])
    LG.update(D, boxes={}, scores={"G1": {"home": 110, "away": 100, "source": "The Odds API scores", "has_box": False}})
    oc = {r["market"]: r["outcome"] for r in _rows(D)}
    assert oc == {"SPREAD": "PUSH", "TOTAL": "WIN", "ML": "LOSS", "TEAM_TOTAL": "WIN"}


def test_crash_during_save_leaves_ledger_unchanged(tmp_path, monkeypatch):
    D = str(tmp_path); _evals(D, [{}, {"player_id": "P2", "side": "under"}])
    real = LG.open_ledger

    class Boom(sqlite3.Connection):
        def executemany(self, *a, **k):
            super().executemany(*a, **k)
            raise RuntimeError("runner killed mid-save")

    def opener(D_):
        real(D_).close()
        c = sqlite3.connect(os.path.join(D_, *LG.LEDGER_DB), factory=Boom); c.row_factory = sqlite3.Row
        return c
    monkeypatch.setattr(LG, "open_ledger", opener)
    with pytest.raises(RuntimeError):
        LG.update(D, boxes=_box(25), scores=_scores())
    monkeypatch.setattr(LG, "open_ledger", real)
    assert _rows(D) == []                                                        # rolled back as a whole
    assert LG.update(D, boxes=_box(25), scores=_scores())["added"] == 2          # both recovered on the next run


def test_branch_copy_survives_state_loss(tmp_path, monkeypatch):
    import importlib.util, shutil
    monkeypatch.setenv("ODDS_STATE_KEY", "test-only-key")
    spec = importlib.util.spec_from_file_location("lb", os.path.join(os.path.dirname(__file__), "..", "scripts", "ci", "ledger_branch.py"))
    lb = importlib.util.module_from_spec(spec); spec.loader.exec_module(lb)
    D = str(tmp_path / "state"); B = str(tmp_path / "branch")
    _evals(D, [{}, {"player_id": "P2"}])
    LG.update(D, boxes=_box(25), scores=_scores())
    a = lb.sync(B, "run1", D)
    assert a["exported"] == 2 and a["file"]
    assert lb.sync(B, "run2", D)["exported"] == 0                                # nothing new: no new file
    os.remove(os.path.join(D, *LG.LEDGER_DB))                                    # state lost
    b = lb.sync(B, "run3", D)
    assert b["restored_into_state"] == 2 and b["exported"] == 0 and len(_rows(D)) == 2
    raw = open(os.path.join(B, a["file"]), "rb").read()
    assert b"fanduel" not in raw                                                 # encrypted at rest


def test_quote_is_paired_with_the_snapshot_in_force_at_capture(tmp_path):
    D = str(tmp_path)
    # the same capture recorded twice by the page: once with the snapshot in force, once with a later (pre-tip) one
    _evals(D, [{"snapshot_id": "LATER", "snapshot_created_at": "2026-11-29T22:00:00+00:00", "p_model": 0.70},
               {"snapshot_id": "S1", "snapshot_created_at": "2026-11-29T19:00:00+00:00", "p_model": 0.55}])
    LG.update(D, boxes=_box(25), scores=_scores())
    r = _rows(D)[0]
    assert r["snapshot_id"] == "S1" and r["p_model"] == 0.55


def test_snapshot_only_after_capture_keeps_result_without_model_probability(tmp_path):
    D = str(tmp_path)
    _evals(D, [{"snapshot_id": "LATER", "snapshot_created_at": "2026-11-29T22:00:00+00:00", "p_model": 0.70}])
    LG.update(D, boxes=_box(25), scores=_scores())
    r = _rows(D)[0]
    assert r["outcome"] == "WIN" and r["p_model"] is None and r["brier"] is None and r["revision_reason"] == "NO_SNAPSHOT_AT_CAPTURE"


def test_existing_row_with_later_snapshot_gets_an_auditable_revision(tmp_path, monkeypatch):
    D = str(tmp_path)
    _evals(D, [{"snapshot_id": "LATER", "snapshot_created_at": "2026-11-29T22:00:00+00:00", "p_model": 0.70}])
    # simulate the V22 row (paired with the later snapshot) written before the fix
    monkeypatch.setattr(LG, "decision_row", lambda rs: {**rs[0], "_snapshot_at_capture": True})
    LG.update(D, boxes=_box(25), scores=_scores())
    monkeypatch.undo()
    out = LG.update(D, boxes=_box(25), scores=_scores())
    r = _rows(D)
    assert out["revised"] == 1 and [x["revision"] for x in r] == [1, 2]
    assert r[0]["p_model"] == 0.70 and r[1]["p_model"] is None and r[1]["revision_reason"] == "NO_SNAPSHOT_AT_CAPTURE"
    assert r[1]["outcome"] == r[0]["outcome"] == "WIN"                        # the result itself is untouched


def test_summary_runs_on_ledger_rows(tmp_path, monkeypatch):
    import importlib.util
    D = str(tmp_path); _evals(D, [{"player_id": f"P{i}", "game_id": f"G{i % 6}"} for i in range(12)])
    boxes = {f"G{k}": _box(25)["G1"] for k in range(6)}
    scores = {f"G{k}": _scores()["G1"] for k in range(6)}
    LG.update(D, boxes=boxes, scores=scores)
    spec = importlib.util.spec_from_file_location("spe2", os.path.join(os.path.dirname(__file__), "..", "scripts", "odds", "settle_pregame_evals.py"))
    sp = importlib.util.module_from_spec(spec); spec.loader.exec_module(sp)
    sqlite3.connect(os.path.join(D, "odds", "pregame_settled.db")).executescript(sp.SCHEMA)
    out = sp.summarize(D)                                                         # ledger rows lack closing_price_other
    assert out["n_total"] == len(_rows(D))


def test_branch_write_check_detects_identity_and_duplicates(tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.setenv("ODDS_STATE_KEY", "test-only-key")
    spec = importlib.util.spec_from_file_location("lb2", os.path.join(os.path.dirname(__file__), "..", "scripts", "ci", "ledger_branch.py"))
    lb = importlib.util.module_from_spec(spec); spec.loader.exec_module(lb)
    D = str(tmp_path / "state"); B = str(tmp_path / "branch")
    os.makedirs(os.path.join(D, "live"))
    _evals(D, [{}])
    LG.update(D, boxes=_box(25), scores=_scores())
    lb.sync(B, "r1", D)
    ok = lb.check(B, "r1", "abc", "abc", D)
    assert ok["ok"] and ok["rows_in_file"] == 1 and ok["duplicates"] == 0
    assert not lb.check(B, "r1", "abc", "def", D)["ok"]                         # push not reflected on the remote
    import shutil
    shutil.copy(os.path.join(B, ok["file"]), os.path.join(B, ok["file"].replace("r1", "r1copy")))
    assert lb.check(B, "r1", "abc", "abc", D)["duplicates"] == 1                 # a duplicated file is caught
