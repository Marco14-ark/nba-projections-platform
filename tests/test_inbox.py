"""Plan B (browser capture inbox): validation, consume-once, staleness, public status. Synthetic bundles only."""
import gzip
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_s = importlib.util.spec_from_file_location("inbox", os.path.join(ROOT, "scripts", "ci", "inbox.py"))
inbox = importlib.util.module_from_spec(_s)
_s.loader.exec_module(inbox)
NOW = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)


def _cap(ts, finals=None):
    return {"captured_at": ts.isoformat(), "schedule": [{"gameId": "0022600300", "t": "2026-11-29T00:00:00Z", "h": 1, "a": 2, "st": 1}],
            "pregame_box": {}, "finals": finals if finals is not None else [], "rosters": [], "injury_pdf_url": None, "injury_pdf_b64": None}


def _put(d, c, name):
    os.makedirs(d, exist_ok=True)
    with gzip.open(os.path.join(d, name), "wt") as f:
        json.dump(c, f)


def test_validate_rejects_malformed_and_future_captures():
    assert inbox.validate(_cap(NOW - timedelta(minutes=5)), NOW) == []
    assert "missing finals" in inbox.validate({k: v for k, v in _cap(NOW).items() if k != "finals"}, NOW)
    assert "captured_at in the future" in inbox.validate(_cap(NOW + timedelta(hours=1)), NOW)
    bad = _cap(NOW, finals=[{"gameId": "1", "actions": [], "box": {"gameId": "2"}}])
    assert any("malformed final" in p for p in inbox.validate(bad, NOW))


def test_newest_capture_consumed_once(tmp_path):
    ib, data = str(tmp_path / "inbox"), str(tmp_path / "data")
    _put(ib, _cap(NOW - timedelta(hours=2)), "capture_20261128T160000.json.gz")
    _put(ib, _cap(NOW - timedelta(minutes=20)), "capture_20261128T174000.json.gz")
    r = inbox.take(ib, data, str(tmp_path / "out.json"), NOW)
    assert r["capture"] == "capture_20261128T174000.json.gz" and r["forecast"] is True
    r2 = inbox.take(ib, data, str(tmp_path / "out.json"), NOW)
    assert r2["capture"] == "capture_20261128T160000.json.gz"
    assert inbox.take(ib, data, str(tmp_path / "out.json"), NOW) is None


def test_stale_capture_never_drives_a_forecast(tmp_path):
    ib, data = str(tmp_path / "inbox"), str(tmp_path / "data")
    _put(ib, _cap(NOW - timedelta(hours=5)), "capture_20261128T130000.json.gz")
    r = inbox.take(ib, data, str(tmp_path / "out.json"), NOW)
    assert r["forecast"] is False                       # finals/settlement only
    _put(ib, _cap(NOW - timedelta(days=4)), "capture_20261124T180000.json.gz")
    assert inbox.take(ib, data, str(tmp_path / "out.json"), NOW) is None


def test_cli_without_inbox_branch_exits_1(tmp_path):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "inbox.py"), "take", str(tmp_path / "nope"),
                        str(tmp_path), str(tmp_path / "o.json")], capture_output=True, text=True)
    assert r.returncode == 1


def test_status_reports_fallback_instead_of_error(tmp_path):
    probe = tmp_path / "probe.json"
    probe.write_text(json.dumps({"schedule (cdn.nba.com)": {"http": 403}, "team roster (stats.nba.com)": {"http": 0}}))
    out = tmp_path / "status.json"
    env = {**os.environ, "STEPS_JSON": json.dumps({"fetch": "failure", "inbox": "success", "cycle": "success", "export": "success"}),
           "NBA_DATA_DIR": str(tmp_path)}
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "status.py"), str(out), str(probe), str(tmp_path / "x.log")],
                   env=env, check=True, capture_output=True)
    st = json.load(open(out))
    assert st["ok"] and st["steps"]["fetch"] == "fallback" and any("browser capture" in w for w in st["warnings"])
    env["STEPS_JSON"] = json.dumps({"fetch": "failure", "inbox": "failure", "cycle": "skipped", "export": "success"})
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "status.py"), str(out), str(probe), str(tmp_path / "x.log")],
                   env=env, check=True, capture_output=True)
    st = json.load(open(out))
    assert not st["ok"] and "source unavailable: schedule (cdn.nba.com)" in st["errors"]
