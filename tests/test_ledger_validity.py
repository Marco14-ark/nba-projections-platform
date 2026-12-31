"""V15: prospective ledger (append-only, metrics, pushes) and forecast validity rules. Synthetic rows only."""
import importlib.util
import os
import sqlite3

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_s = importlib.util.spec_from_file_location("ledger", os.path.join(ROOT, "scripts", "odds", "prospective_ledger.py"))
LG = importlib.util.module_from_spec(_s)
_s.loader.exec_module(LG)


def _db(tmp_path, rows):
    (tmp_path / "odds").mkdir()
    L = sqlite3.connect(tmp_path / "odds" / "prospective_ledger.db")
    L.executescript(LG.SCHEMA)
    for i, (p, outcome, price) in enumerate(rows):
        L.execute("INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (f"S{i}", f"G{i}", f"2026-11-{10 + i % 15:02d}T00:00:00Z", "the_odds_api", "dk", "PTS", "", f"P{i}", "over",
                   "t", 20.5, price, -110, "t2", 20.5, -110, -110, p, 0.0, 0.0, 20.0, 22.0, 2.0, outcome, "now"))
    L.commit()
    return L


def test_ledger_is_append_only(tmp_path):
    L = _db(tmp_path, [(0.6, "win", -110)])
    with pytest.raises(sqlite3.DatabaseError):
        L.execute("DELETE FROM ledger")
    with pytest.raises(sqlite3.DatabaseError):
        L.execute("UPDATE ledger SET outcome='loss'")


def test_summary_metrics_exclude_pushes_and_have_intervals(tmp_path):
    rows = [(0.7, "win", -110)] * 7 + [(0.7, "loss", -110)] * 3 + [(0.5, "push", -110)] * 2
    _db(tmp_path, rows)
    s = LG.summarize(str(tmp_path))
    m = s["markets"]["PTS"]
    assert m["n"] == 12 and m["n_push"] == 2
    assert m["brier_model"] == pytest.approx(0.7 * 0.09 + 0.3 * 0.49)
    assert m["brier_ci95"][0] <= m["brier_model"] <= m["brier_ci95"][1]
    assert m["flat_roi_all_sides"] == pytest.approx((7 * 100 / 110 - 3) / 12)
    assert sum(b["n"] for b in m["calibration"]) == 10


def test_validity_rules():
    _e = importlib.util.spec_from_file_location("exp_fn", os.path.join(ROOT, "scripts", "export_web.py"))
    src = open(os.path.join(ROOT, "scripts", "export_web.py")).read()
    ns = {}
    start, end = src.index("WRANK = {"), src.index("REJECT = {")
    from datetime import datetime, timedelta, timezone
    ns["_dt"] = lambda s: datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    ns["timedelta"] = timedelta
    exec(src[start:end], ns)
    now = datetime(2026, 11, 28, 20, 0, tzinfo=timezone.utc)
    tip = now + timedelta(minutes=80)                                  # 90M window due
    pl = {("BASE", "P1"): {"player_id": "P1", "player": "A", "minutes": {"mean": 30}, "p_dnp": 0.02}}
    inj = {"home": [], "away": []}
    f = {"window": "6H", "created_at": (now - timedelta(hours=5)).isoformat(), "publication": {"GAME": "SINGLE", "PROPS": "SINGLE"},
         "freshness": {"quality": "COMPLETE"}}
    v = ns["validity"](f, pl, inj, tip, now, False)
    assert v["status"] == "REFRESH_PENDING" and v["reasons"][0].startswith("REFRESH_PENDING:6H->90M") and not v["evaluable"]      # V56
    f["window"] = "90M"; f["created_at"] = (now - timedelta(minutes=5)).isoformat()
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "CURRENT"
    # an older snapshot re-checked by the model inside the 90M window counts as current
    f["created_at"] = (now - timedelta(hours=5)).isoformat(); f["revalidated"] = {"window": "90M", "at": (now - timedelta(minutes=3)).isoformat()}
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "CURRENT"
    f["revalidated"] = None; f["created_at"] = (now - timedelta(minutes=5)).isoformat()
    inj["home"] = [{"player_id": "P1", "status": "QUESTIONABLE", "after_snapshot": True, "changed_after_snapshot": True, "observed_at": (now - timedelta(minutes=2)).isoformat()}]
    v = ns["validity"](f, pl, inj, tip, now, False)
    assert v["status"] == "OUTDATED" and v["player_invalid"] == {"P1": "QUESTIONABLE"}
    # the same status re-published after the snapshot is not a change
    inj["home"] = [{"player_id": "P1", "status": "QUESTIONABLE", "after_snapshot": True, "changed_after_snapshot": False}]
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "CURRENT"
    # the alert does not clear by itself: only a model run after the news (re-check) incorporates it
    inj["home"] = [{"player_id": "P1", "status": "OUT", "after_snapshot": True, "changed_after_snapshot": True, "observed_at": (now - timedelta(minutes=2)).isoformat()}]
    f["revalidated"] = {"window": "EVENT", "at": (now - timedelta(minutes=10)).isoformat()}
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "OUTDATED"          # re-check BEFORE the news
    f["revalidated"] = {"window": "EVENT", "at": (now - timedelta(minutes=1)).isoformat()}
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "CURRENT"           # re-check AFTER the news
    f["revalidated"] = None
    inj["home"] = []
    f["publication"]["PROPS"] = "CONDITIONAL"
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "CONDITIONAL"
    f["publication"]["PROPS"] = "SINGLE"
    f["freshness"]["quality"] = "STALE_STATS"
    assert ns["validity"](f, pl, inj, tip, now, False)["status"] == "STALE_STATS"
