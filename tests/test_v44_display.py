"""V44 display merge: V17 experimental per game only with the same information as the Champion; Champion fallback."""
import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("merge_display", os.path.join(ROOT, "scripts", "merge_display.py"))
M = importlib.util.module_from_spec(spec); spec.loader.exec_module(M)
LAY = "info-1"


def _export(d, stack, layers, created="2026-12-07T23:00:00+00:00", value=False):
    os.makedirs(os.path.join(d, "games"), exist_ok=True)
    games = []
    for gid in ("G1", "G2"):
        lay = layers.get(gid)
        if lay is None:
            continue
        f = {"snapshot_id": f"{stack}:{gid}", "stack": stack, "info_fp": lay, "created_at": created, "has_distributions": True,
             "game_markets": [{"label": "BASE", "markets": {"p_home_win": 0.6 if stack == "V17" else 0.5}}],
             "odds": {"rows": [{"decision": "VALUE" if value else "NO_BET", "game_id": gid}]}}
        json.dump({"game_id": gid, "tip_utc": "2026-12-08T00:00:00+00:00", "forecast": f}, open(os.path.join(d, "games", f"{gid}.json"), "w"))
        games.append({"game_id": gid, "tip_utc": "2026-12-08T00:00:00+00:00", "forecast": {k: f[k] for k in ("snapshot_id", "stack", "info_fp", "created_at", "has_distributions")}})
    json.dump({"games": games}, open(os.path.join(d, "slate.json"), "w"))
    json.dump({"rows": [{"game_id": g["game_id"], "decision": "VALUE" if value else "NO_BET"} for g in games], "n_total": len(games)},
              open(os.path.join(d, "opportunities.json"), "w"))


def _run(tmp, v_layers, check=None, value=False, env=None):
    ch, v, out = (os.path.join(tmp, x) for x in ("ch", "v", "out"))
    _export(ch, "CHAMPION", {"G1": LAY, "G2": LAY})
    if v_layers is not None:
        _export(v, "V17", v_layers, value=value)
    cp = None
    if check is not None:
        cp = os.path.join(tmp, "check.json"); json.dump(check, open(cp, "w"))
    old = os.environ.get("DISPLAY_MODEL")
    if env:
        os.environ["DISPLAY_MODEL"] = env
    try:
        M.main(ch, v, out, cp)
    finally:
        if env:
            os.environ.pop("DISPLAY_MODEL") if old is None else os.environ.__setitem__("DISPLAY_MODEL", old)
    return out, json.load(open(os.path.join(out, "display.json")))


def test_same_information_shows_v17_and_keeps_champion_copy(tmp_path):
    out, s = _run(str(tmp_path), {"G1": LAY, "G2": "info-2"}, check={"n_problems": 0}, value=True)
    assert s["games"]["G1"]["model"] == "V17"
    assert s["games"]["G2"]["model"] == "CHAMPION" and "misma información" in s["games"]["G2"]["reason"]
    g1 = json.load(open(os.path.join(out, "games", "G1.json")))
    assert g1["forecast"]["stack"] == "V17" and g1["forecast"]["display"]["model"] == "V17"
    assert g1["forecast"]["odds"]["rows"][0]["decision"] == "NO_BET"                       # never VALOR for V17
    assert json.load(open(os.path.join(out, "champion", "games", "G1.json")))["forecast"]["stack"] == "CHAMPION"
    g2 = json.load(open(os.path.join(out, "games", "G2.json")))
    assert g2["forecast"]["stack"] == "CHAMPION" and g2["forecast"]["display"]["fallback_reason"]
    opp = json.load(open(os.path.join(out, "opportunities.json")))["rows"]
    assert {(o["game_id"], o.get("model")) for o in opp} == {("G1", "V17"), ("G2", None)}


def test_missing_or_invalid_v17_export_falls_back_everywhere(tmp_path):
    _, s = _run(str(tmp_path / "a"), None)
    assert all(v["model"] == "CHAMPION" for v in s["games"].values())
    _, s = _run(str(tmp_path / "b"), {"G1": LAY, "G2": LAY}, check={"n_problems": 3})
    assert all(v["model"] == "CHAMPION" and "validación" in v["reason"] for v in s["games"].values())


def test_rollback_switch(tmp_path):
    _, s = _run(str(tmp_path), {"G1": LAY, "G2": LAY}, check={"n_problems": 0}, env="CHAMPION")
    assert all(v["model"] == "CHAMPION" for v in s["games"].values())


def test_post_tip_v17_snapshot_rejected(tmp_path):
    ch, v, out = (os.path.join(str(tmp_path), x) for x in ("ch", "v", "out"))
    _export(ch, "CHAMPION", {"G1": LAY, "G2": LAY})
    _export(v, "V17", {"G1": LAY, "G2": LAY}, created="2026-12-08T00:05:00+00:00")
    M.main(ch, v, out, None)
    s = json.load(open(os.path.join(out, "display.json")))
    assert all(x["model"] == "CHAMPION" for x in s["games"].values())


def test_v14_primary_over_v17_view_with_fallback(tmp_path):
    """V47: V14 is the main view; a game V14 cannot show keeps the V17 view (last working model), else the Champion."""
    t = str(tmp_path)
    ch, v17, v14, base, out = (os.path.join(t, x) for x in ("ch", "v17", "v14", "base", "out"))
    _export(ch, "CHAMPION", {"G1": LAY, "G2": LAY})
    _export(v17, "V17", {"G1": LAY, "G2": LAY})
    _export(v14, "V14", {"G1": LAY, "G2": "info-2"}, value=True)          # G2: V14 used other information
    os.environ["MERGE_CHAMPION_COPY"] = "0"
    try:
        M.main(ch, v17, base, None)
    finally:
        os.environ.pop("MERGE_CHAMPION_COPY")
    os.environ["MERGE_MODEL"] = "V14"
    try:
        M.main(ch, v14, out, None, base)
    finally:
        os.environ.pop("MERGE_MODEL")
    s = json.load(open(os.path.join(out, "display.json")))
    assert s["games"]["G1"]["model"] == "V14" and s["games"]["G2"]["model"] == "V17"
    g1 = json.load(open(os.path.join(out, "games", "G1.json")))["forecast"]
    assert g1["stack"] == "V14" and g1["display"]["stack"] == "STACK_V14_USAGE" and g1["odds"]["rows"][0]["decision"] == "NO_BET"
    g2 = json.load(open(os.path.join(out, "games", "G2.json")))["forecast"]
    assert g2["stack"] == "V17" and g2["display"]["primary_unavailable"]["model"] == "V14"
    assert json.load(open(os.path.join(out, "champion", "games", "G2.json")))["forecast"]["stack"] == "CHAMPION"
    assert not os.path.exists(os.path.join(base, "champion"))


def test_v18b_primary_chain_v14_v17_champion(tmp_path):
    """V52: V18-B is the main view; per game V18-B -> V14 -> V17 -> Champion, each only with a valid same-information
    pregame snapshot; VALUE never shown for an experimental model; the Champion export is kept intact."""
    t = str(tmp_path)
    ch, v17, v14, v18b, b17, b14, out = (os.path.join(t, x) for x in ("ch", "v17", "v14", "v18b", "b17", "b14", "out"))
    _export(ch, "CHAMPION", {"G1": LAY, "G2": LAY})
    _export(v17, "V17", {"G1": LAY, "G2": LAY})
    _export(v14, "V14", {"G1": LAY, "G2": LAY})
    _export(v18b, "V18B", {"G1": LAY, "G2": "info-2"}, value=True)        # G2: V18-B used other information -> V14
    os.environ["MERGE_CHAMPION_COPY"] = "0"
    try:
        M.main(ch, v17, b17, None)
        os.environ["MERGE_MODEL"] = "V14"
        M.main(ch, v14, b14, None, b17)
    finally:
        os.environ.pop("MERGE_CHAMPION_COPY"); os.environ.pop("MERGE_MODEL", None)
    os.environ["MERGE_MODEL"] = "V18B"
    try:
        M.main(ch, v18b, out, None, b14)
    finally:
        os.environ.pop("MERGE_MODEL")
    s = json.load(open(os.path.join(out, "display.json")))
    assert s["model"] == "V18B" and s["stack"] == "STACK_V18B_ROLE" and "validación en curso" in s["label"]
    assert s["games"]["G1"]["model"] == "V18B" and s["games"]["G2"]["model"] == "V14"
    g1 = json.load(open(os.path.join(out, "games", "G1.json")))["forecast"]
    assert g1["stack"] == "V18B" and g1["odds"]["rows"][0]["decision"] == "NO_BET"
    assert json.load(open(os.path.join(out, "games", "G2.json")))["forecast"]["display"]["primary_unavailable"]["model"] == "V18B"
    assert json.load(open(os.path.join(out, "champion", "games", "G1.json")))["forecast"]["stack"] == "CHAMPION"


def test_cycle_publishes_v18b_main_with_v14_v17_views():
    y = open(os.path.join(ROOT, ".github", "workflows", "nba-cycle.yml")).read()
    assert 'PM="${PRIMARY_MODEL:-V18B}"' in y and "EXPORT_STACK=STACK_V18B_ROLE python scripts/export_web.py" in y
    assert 'cp -r "$RUNNER_TEMP/view_v14" state/web/data/v14' in y and 'cp -r "$RUNNER_TEMP/view_v17" state/web/data/v17' in y
    h = open(os.path.join(ROOT, "web", "index.html")).read()
    assert 'V14: "data/v14/"' in h and "V18-B <em>exp.</em>" in h
