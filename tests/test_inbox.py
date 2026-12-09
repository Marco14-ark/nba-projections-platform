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


# ------------------------------------------------------------------ cloud-only degraded mode (no Mac, no browser)
def _run_fetch(tmp_path, monkeypatch, stored=True, pdf_ok=True):
    import io
    import runpy
    import urllib.error
    import urllib.request
    data = tmp_path / "data"
    (data / "live").mkdir(parents=True)
    now = datetime.now(timezone.utc)
    if stored:
        sched = [{"gameId": "0022600001", "t": (now - timedelta(days=1)).isoformat(), "h": 1, "a": 2, "st": 3},
                 {"gameId": "0022600002", "t": (now - timedelta(hours=5)).isoformat(), "h": 3, "a": 4, "st": 1},   # unknown result
                 {"gameId": "0022600003", "t": (now + timedelta(hours=5)).isoformat(), "h": 5, "a": 6, "st": 1}]
        json.dump({"captured_at": (now - timedelta(hours=8)).isoformat(), "schedule": sched,
                   "rosters": [{"TeamID": 5, "PLAYER_ID": 9, "PLAYER": "A B", "POSITION": "G"}]},
                  open(data / "live" / "bundle_20261128T0000.json", "w"))
    calls = []

    def fake(req, timeout=0):
        u = req.full_url
        calls.append(u)
        if "ak-static" in u and pdf_ok:
            return io.BytesIO(b"%PDF-1.4 synthetic")
        raise urllib.error.HTTPError(u, 403 if "cdn.nba.com" in u else 404, "x", {}, None)

    class R(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: R(fake(req, timeout).getvalue()))
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setenv("NBA_DATA_DIR", str(data))
    gh = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh))
    out = tmp_path / "cap.json"
    monkeypatch.setattr(sys, "argv", ["fetch_capture.py", str(out)])
    code = 0
    try:
        runpy.run_path(os.path.join(ROOT, "scripts", "fetch_capture.py"), run_name="__main__")
    except SystemExit as e:
        code = e.code
    return code, out, data, gh, calls


def test_degraded_mode_uses_stored_schedule_and_live_injury_report(tmp_path, monkeypatch):
    code, out, data, gh, calls = _run_fetch(tmp_path, monkeypatch)
    assert code in (0, None)
    c = json.load(open(out))
    assert c["source"] == "CLOUD_DEGRADED" and c["degraded"]
    assert [g["gameId"] for g in c["schedule"] if not g.get("from_reference")] == ["0022600001", "0022600003"]     # past game with unknown result dropped
    assert all(g["gameId"] in ("0022601229", "0022601230", "0022601201", "0022601202", "0022601203", "0022601204", "0062600001")
               for g in c["schedule"] if g.get("from_reference"))                    # V47: only official Cup knockout games are added
    assert c["finals"] == [] and c["pregame_box"] == {} and c["injury_pdf_b64"]
    assert c["rosters"] and json.load(open(data / "live" / "data_source.json"))["state"] == "DEGRADED"
    assert "capture=degraded" in gh.read_text()
    assert c["schedule_captured_at"] != c["captured_at"]                              # schedule keeps its real age
    assert c["rosters_captured_at"] and c["rosters_captured_at"] < c["captured_at"]   # roster keeps its real age too
    assert sum("cdn.nba.com" in u for u in calls) == 1                               # blocked endpoint not hammered
    assert not any("stats.nba.com" in u for u in calls)


def test_no_stored_schedule_is_data_unavailable(tmp_path, monkeypatch):
    code, out, data, gh, calls = _run_fetch(tmp_path, monkeypatch, stored=False)
    assert code and not out.exists()
    assert json.load(open(data / "live" / "data_source.json"))["state"] == "UNAVAILABLE"


def test_status_degraded_is_stale_not_error(tmp_path):
    (tmp_path / "live").mkdir()
    json.dump({"state": "DEGRADED", "detail": ["schedule: stored copy"]}, open(tmp_path / "live" / "data_source.json", "w"))
    probe = tmp_path / "probe.json"
    probe.write_text(json.dumps({"schedule (cdn.nba.com)": {"http": 403}}))
    out = tmp_path / "status.json"
    env = {**os.environ, "STEPS_JSON": json.dumps({"fetch": "success", "inbox": "failure", "cycle": "success", "export": "success"}),
           "NBA_DATA_DIR": str(tmp_path)}
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "status.py"), str(out), str(probe), str(tmp_path / "x.log")],
                   env=env, check=True, capture_output=True)
    st = json.load(open(out))
    assert st["ok"] and st["data_state"] == "DEGRADED" and any(w.startswith("STALE DATA") for w in st["warnings"])
