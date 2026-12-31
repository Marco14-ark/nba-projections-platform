"""V42 fast path near tip: operational ordering only (no model change, no timestamp rewrite)."""
import importlib.util
import os
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ci"))
import urgent  # noqa: E402


def test_freeze_order_priority_first_rest_kept():
    shadows = ["STACK_V3_SIGMA", "STACK_V14_USAGE", "STACK_V11_STARTERS", "STACK_V5_PACE", "STACK_V15_EST_RATES",
               "STACK_V16_A2_STARTERS", "STACK_V18B_ROLE"]
    o = urgent.freeze_order(shadows)
    assert o[:5] == ["STACK_V18B_ROLE", "STACK_V14_USAGE", "STACK_V16_A2_STARTERS", "STACK_V11_STARTERS", "STACK_V15_EST_RATES"]
    assert o[5:] == ["STACK_V3_SIGMA", "STACK_V5_PACE"] and sorted(o) == sorted(shadows)


def test_urgent_games_window(tmp_path):
    db = tmp_path / "p.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE games (game_id TEXT, tip_utc TEXT, status INTEGER)")
    c.executemany("INSERT INTO games VALUES (?,?,?)", [("A", "2026-12-05T00:20:00+00:00", 1), ("B", "2026-12-05T00:50:00+00:00", 1),
                                                         ("C", "2026-12-04T23:50:00+00:00", 2), ("D", "2026-12-05T00:10:00+00:00", 3)])
    c.commit(); c.close()
    now = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
    assert urgent.urgent_games(str(db), now) == ["A"]            # within 40 min, not started, not final
    assert urgent.urgent_games(str(tmp_path / "missing.db"), now) == []


def test_last_timer_target_inside_15m_window():
    spec = importlib.util.spec_from_file_location("nw", os.path.join(ROOT, "scripts", "ci", "next_window.py"))
    nw = importlib.util.module_from_spec(spec); spec.loader.exec_module(nw)
    assert nw.OFFSETS[-1] == 10 and 9 <= nw.OFFSETS[-1] < 15
    assert all(a - b >= 6 for a, b in zip(nw.OFFSETS, nw.OFFSETS[1:]))      # never merged into the previous target


def test_workflow_defers_only_read_only_reports():
    wf = open(os.path.join(ROOT, ".github", "workflows", "nba-cycle.yml")).read()
    assert "scripts/ci/urgent.py" in wf and "--urgent" in wf
    assert "steps.urgent.outputs.urgent != 'true'" not in wf                 # V59: the heavy reports are in maintenance.yml
    mt = open(os.path.join(ROOT, ".github", "workflows", "maintenance.yml")).read()
    for heavy in ("props_audit.py", "starters_audit.py", "performance_report.py", "validate_vs_market.py", "player_photos.py", "probe.py"):
        assert heavy in mt and heavy not in wf
    for must_run in ("id: odds", "id: export", "id: persist"):
        blk = wf.split(must_run, 1)[1].split("\n      - name:", 1)[0]
        assert "steps.urgent" not in blk


def test_cycle_settles_after_freeze_when_urgent():
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert "freeze_order(SHADOWS)" in src
    assert src.index("if not URGENT:\n    settle_all()") < src.index('log["forecast"] = {}') < src.index("if URGENT:\n    settle_all()")


def test_urgent_run_freezes_only_the_main_model_next_to_the_champion():
    allsh = ["STACK_V3_SIGMA", "STACK_V13_TOTALS", "STACK_V16_A2_STARTERS", "STACK_V17_BOX_VOLUME", "STACK_V18_ROLE",
             "STACK_V14_USAGE", "STACK_V18B_ROLE", "STACK_V11_STARTERS"]
    assert urgent.urgent_shadows(allsh) == ["STACK_V18B_ROLE"]
    assert urgent.MAIN_STACK == "STACK_V18B_ROLE"
    assert urgent.URGENT_MIN == 40
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert "set(urgent_shadows(SHADOWS)) if URGENT" in src


def test_main_model_frozen_before_the_champion():
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    i = src.index('_main = "SHADOW:" + MAIN_STACK')
    assert i < src.index("for cat, args in runs.items()}") and 'runs = {_main: runs[_main]' in src
