"""V59: T-10 fast lane (own job, delta merge, overlay without undoing, measured publication time)."""
import importlib.util, json, os, sqlite3, subprocess, sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from nba_platform.ops import fastlane as F  # noqa: E402

NOW = datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc)


def _g(gid, minutes, status="SCHEDULED"):
    return {"game_id": gid, "tip_utc": (NOW + timedelta(minutes=minutes)).isoformat(), "status": status}


def _lane(monkeypatch=None, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    s = importlib.util.spec_from_file_location("fl_t", os.path.join(ROOT, "scripts", "ci", "fastlane.py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


def test_next_group_same_tip_together_and_skips_done_started_or_too_late():
    g = [_g("A", 30), _g("B", 30), _g("C", 90), _g("D", 2), _g("E", 20, "LIVE")]
    assert F.next_group(g, NOW, set())[1] == ["A", "B"]
    assert F.next_group(g, NOW, {"A", "B"})[1] == ["C"]
    assert F.next_group(g, NOW, {"A", "B", "C"}) is None
    assert F.LEAD_MIN < 15 and 15 < F.PREP_MIN < 22 and F.PREP_MIN - F.LEAD_MIN >= 6          # inside the 15M window; preparation never delays it


def _db(p, rows, inj=()):
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE forecast_snapshots (snapshot_id TEXT PRIMARY KEY, created_at TEXT, superseded_by TEXT);
        CREATE TABLE job_runs (job_id TEXT PRIMARY KEY, status TEXT);
        CREATE TABLE injury_status (obs_id INTEGER PRIMARY KEY AUTOINCREMENT, player_id TEXT, game_id TEXT, status TEXT, origin TEXT, source TEXT, report_ts TEXT, observed_at TEXT);
        CREATE TRIGGER nd BEFORE DELETE ON forecast_snapshots BEGIN SELECT RAISE(ABORT,'no'); END;""")
    c.executemany("INSERT INTO forecast_snapshots VALUES (?,?,?)", rows)
    c.executemany("INSERT INTO injury_status (player_id, game_id, status, origin, source, report_ts, observed_at) VALUES (?,?,?,?,?,?,?)", inj)
    c.commit(); c.close()


def test_delta_merge_adds_only_new_rows_and_never_changes_existing(tmp_path):
    a, b = str(tmp_path / "a.db"), str(tmp_path / "b.db")
    i1 = ("p1", "g", "OUT", "OFFICIAL", "r", "t1", "t1")
    for p in (a, b):
        _db(p, [("s1", "t1", None)], [i1])
    m = F.marks(a)
    c = sqlite3.connect(a)
    c.execute("INSERT INTO forecast_snapshots VALUES ('s2','t2',NULL)"); c.execute("UPDATE forecast_snapshots SET superseded_by='s2' WHERE snapshot_id='s1'")
    c.execute("INSERT INTO injury_status (player_id, game_id, status, origin, source, report_ts, observed_at) VALUES ('p2','g','OUT','OFFICIAL','r','t2','t2')")
    c.commit(); c.close()
    c = sqlite3.connect(b)                                          # the normal cycle wrote its own observation meanwhile
    c.execute("INSERT INTO injury_status (player_id, game_id, status, origin, source, report_ts, observed_at) VALUES ('p9','g','OUT','OFFICIAL','r','t2','t2')"); c.commit(); c.close()
    d = json.loads(json.dumps(F.make_delta(a, m)))
    assert F.merge_delta(b, d) == {"forecast_snapshots": 1, "injury_status": 1}
    assert F.merge_delta(b, d) == {}                                # idempotent
    c = sqlite3.connect(b)
    assert c.execute("SELECT * FROM forecast_snapshots ORDER BY 1").fetchall() == [("s1", "t1", "s2"), ("s2", "t2", None)]
    assert [r[0] for r in c.execute("SELECT player_id FROM injury_status ORDER BY obs_id")] == ["p1", "p9", "p2"]


def _site(d, created, status="SCHEDULED", price=1):
    os.makedirs(os.path.join(d, "games")); os.makedirs(os.path.join(d, "players"))
    tm = {"home": {"tri": "OKC"}, "away": {"tri": "MIA"}}
    f = {"created_at": created, "display": {"model": "V18B"}}
    w = lambda x, p: json.dump(x, open(os.path.join(d, p), "w"))
    w({"game_id": "G", **tm, "forecast": f, "experimental": []}, "games/G.json")
    w({"games": [{"game_id": "G", "tip_utc": "2027-01-01T01:00:00+00:00", "status": status, "forecast": f}, {"game_id": "X", "forecast": {"created_at": "z"}}]}, "slate.json")
    w({"rows": [{"game_id": "G", "price": price}, {"game_id": "X", "price": 9}], "n_total": 2}, "opportunities.json")
    for t in ("OKC", "MIA"):
        w({"p" + t: {"upcoming": [{"game_id": "G", "date_et": "1", "v": created}, {"game_id": "X", "date_et": "2"}]}}, f"players/{t}.json")
    w({"games": {"G": {"model": "V14"}, "X": {"model": "V14"}}}, "display.json")
    return d


def test_overlay_replaces_only_that_game_and_never_goes_back(tmp_path):
    new, old = _site(str(tmp_path / "n"), "2027-01-01T00:49", price=5), _site(str(tmp_path / "o"), "2027-01-01T00:32")
    p = F.cut(new, "G")
    assert F.overlay(old, p) and not F.overlay(old, p)
    r = lambda x: json.load(open(os.path.join(old, x)))
    assert r("games/G.json")["forecast"]["created_at"].endswith("00:49")
    assert [o["price"] for o in r("opportunities.json")["rows"]] == [9, 5]
    assert [u.get("v") for u in r("players/OKC.json")["pOKC"]["upcoming"]] == ["2027-01-01T00:49", None]
    assert r("display.json")["games"] == {"G": {"model": "V18B"}, "X": {"model": "V14"}}
    assert not F.overlay(_site(str(tmp_path / "later"), "2027-01-01T00:55"), p)              # the site is newer
    assert not F.overlay(_site(str(tmp_path / "live"), "2027-01-01T00:32", "LIVE"), p)       # already started


def test_t10_summary_counts_only_measured_publication():
    t = "2027-01-01T01:00:00+00:00"
    late = datetime(2027, 1, 1, 3, tzinfo=timezone.utc)
    s = F.t10_summary([{"game_id": "a", "tip_utc": t, "live_at": "2027-01-01T00:52:00+00:00"}, {"game_id": "b", "tip_utc": t, "live_at": "2027-01-01T01:06:00+00:00"},
                       {"game_id": "c", "tip_utc": t, "pushed_at": "2027-01-01T00:59:00+00:00"}], late)
    assert s["counts"] == {"ON_TIME": 1, "LATE": 1, "LOST": 1, "PENDING": 0}
    assert {x["game_id"]: x["margin_min"] for x in s["games"]} == {"a": 8.0, "b": -6.0, "c": None}


def test_lane_uses_the_cycles_own_v18b_settings(monkeypatch):
    a = _lane(monkeypatch).stack_args("STACK_V18B_ROLE")
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert '"STACK_V18B_ROLE": ' + a[3].replace("true", "True") in src
    assert json.loads(a[5])["use_gamma"] == 1.062


def test_cycle_publish_never_undoes_a_t10(tmp_path, monkeypatch):
    """a normal cycle with an older page publishes after the lane: the T-10 evaluation stays on the page"""
    remote = str(tmp_path / "r.git")
    subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
    m = _lane(monkeypatch, LANE_REMOTE=remote, RUNNER_TEMP=tmp_path, GITHUB_REPOSITORY="o/r")
    lane = m.lane_clone(str(tmp_path / "lane"))
    os.makedirs(os.path.join(lane, "site"))
    json.dump({"main": F.cut(_site(str(tmp_path / "n"), "2027-01-01T00:49"), "G"), "champion": None}, open(os.path.join(lane, "site", "G.json"), "w"))
    m.lane_push(lane, "x")
    st = str(tmp_path / "site"); os.makedirs(st); _site(os.path.join(st, "data"), "2027-01-01T00:32")
    m.publish_site(st)
    m.publish_site(st)                                              # a second publication on top of an existing page
    out = subprocess.run(["git", "--git-dir", remote, "show", "gh-pages:data/games/G.json"], capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["forecast"]["created_at"].endswith("00:49")
    assert subprocess.run(["git", "--git-dir", remote, "rev-list", "--count", "gh-pages"], capture_output=True, text=True).stdout.strip() == "1"


def test_lane_has_its_own_queue_and_is_never_cancelled():
    y = open(os.path.join(ROOT, ".github", "workflows", "pregame-fast.yml")).read()
    assert "group: pregame-fast" in y and "cancel-in-progress: false" in y
    c = open(os.path.join(ROOT, ".github", "workflows", "nba-cycle.yml")).read()
    assert "group: nba-cycle" in c and "fastlane.py merge state/data" in c and "fastlane.py publish _site" in c and "push -f" not in c.split("Publish site")[1]


def test_page_is_published_before_settlement_state_and_reports():
    c = open(os.path.join(ROOT, ".github", "workflows", "nba-cycle.yml")).read()
    at = [c.index(x) for x in ("id: fetch", "id: cycle", "id: odds\n", "id: export", "id: publish", "id: settle_evals", "id: health\n", "id: persist", "id: publish")]
    assert at[:-1] == sorted(at[:-1])
    assert "state_tool.py clone state" in c and "state_tool.py save state" in c and "ref: state" not in c
    m = open(os.path.join(ROOT, ".github", "workflows", "maintenance.yml")).read()
    assert "group: maintenance" in m and "origin state" not in m and "state_tool.py save" not in m      # never writes the state


def test_state_save_carries_retired_databases_without_downloading_them(tmp_path):
    g = lambda *a, d=None: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=d, check=True, capture_output=True, text=True).stdout
    r, s, c = (str(tmp_path / x) for x in "rsc")
    g("init", "-q", "--bare", r); g("--git-dir", r, "config", "uploadpack.allowFilter", "true"); g("--git-dir", r, "config", "uploadpack.allowAnySHA1InWant", "true")
    os.makedirs(os.path.join(s, "data", "live")); old = os.path.join(s, "data", "live", "shadow_STACK_V3_SIGMA.db.gz.part00")
    open(old, "wb").write(os.urandom(5000)); open(os.path.join(s, "data", "a.json"), "w").write("1")
    g("init", "-q", "-b", "state", d=s); g("add", "-A", d=s); g("commit", "-qm", "s", d=s); g("push", "-q", r, "state", d=s)
    env = {**os.environ, "STATE_REMOTE": "file://" + r}
    t = lambda *a: subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "state_tool.py"), *a], env=env, capture_output=True, text=True)
    assert t("clone", c).returncode == 0 and not os.path.exists(os.path.join(c, "data", "live"))
    open(os.path.join(c, "data", "b.json"), "w").write("2")
    x = t("save", c, "m")
    assert x.returncode == 0, x.stderr
    assert g("--git-dir", r, "ls-tree", "-r", "--name-only", "state").split() == ["data/a.json", "data/b.json", "data/live/shadow_STACK_V3_SIGMA.db.gz.part00"]
    assert subprocess.run(["git", "--git-dir", r, "show", "state:data/live/shadow_STACK_V3_SIGMA.db.gz.part00"], capture_output=True).stdout == open(old, "rb").read()


def test_a_started_game_without_a_measured_t10_is_reported(tmp_path):
    s = importlib.util.spec_from_file_location("h59", os.path.join(ROOT, "scripts", "ci", "health.py"))
    h = importlib.util.module_from_spec(s); s.loader.exec_module(h)
    os.makedirs(tmp_path / "live")
    c = sqlite3.connect(tmp_path / "live" / "prospective.db")
    c.execute("CREATE TABLE games (game_id TEXT, tip_utc TEXT, home_team_id INT, away_team_id INT)")
    c.executemany("INSERT INTO games VALUES (?,?,1,2)", [("ok", "2027-01-02T01:00:00+00:00"), ("late", "2027-01-02T01:00:00+00:00"), ("never", "2027-01-02T02:00:00+00:00"), ("next", "2027-01-02T09:00:00+00:00")])
    c.commit(); c.close()
    json.dump({"games": [{"game_id": "ok", "state": "ON_TIME", "live_at": "x"}, {"game_id": "late", "state": "LATE", "live_at": "y"}]}, open(tmp_path / "live" / "t10.json", "w"))
    assert [(g, l) for g, _, l in h.t10_lost(str(tmp_path), datetime(2027, 1, 2, 4, tzinfo=timezone.utc))] == [("late", "y"), ("never", None)]
