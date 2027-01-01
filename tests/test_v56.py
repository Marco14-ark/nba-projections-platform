"""V56: conditional distributions, team evidence, carried absences, projection changes, retired shadows, market states."""
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from nba_platform.core.enums import AvailabilityStatus as S
from nba_platform.pipeline import availability as AV
from nba_platform.roster import transactions as TR
from nba_platform.sim.conditional import given_played, summary

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()


def _load(rel, name):
    sp = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


# ------------------------------------------------------------------ distribution given that he plays
def test_given_played_equals_removing_the_simulations_without_him():
    rng = np.random.default_rng(1)
    plays = rng.random(10000) < 0.7
    x = np.where(plays, rng.poisson(6, 10000), 0)
    counts = np.bincount(x)
    got = given_played(0, counts, 1 - plays.mean())
    assert got == np.bincount(x[plays]).tolist()
    s = summary(0, got)
    assert s["mean"] == pytest.approx(x[plays].mean()) and s["fair_line"] == np.floor(np.median(x[plays])) + 0.5


def test_given_played_leaves_other_cases_untouched():
    c = [100, 5000, 4900]
    assert given_played(0, c, 0) == c and given_played(0, c, None) == c
    assert given_played(3, c, 0.3) == c                        # a zero is impossible in these counts
    assert given_played(0, c, 0.3) == c                        # fewer zeros than simulations without him: not the same run
    assert given_played(0, [9700, 300], 0.96) == [9700, 300]   # too few simulations with him


# ------------------------------------------------------------------ transactions page
WIKI = """== Trades ==
{| class="wikitable"
|-
| rowspan="1" | December 16<ref>{{cite web|url=https://www.nba.com/news/x-trade|title=a}}</ref>
| To [[Denver Nuggets]]
* [[Kris Dunn]]
| To [[Los Angeles Clippers]]
* [[Aaron Gordon (basketball)|Aaron Gordon]]
|-
| Reported
| To [[Golden State Warriors]]
* [[Anthony Davis]]
| To [[Washington Wizards]]
* [[Draymond Green]]
|}
== Other ==
"""


def test_transactions_are_official_only_when_the_release_was_read():
    r = TR.resolve(TR.parse(WIKI), [{"player_id": "P1", "name": "Kris Dunn", "team": 1610612746}, {"player_id": "P2", "name": "Aaron Gordon", "team": 1610612743},
                                    {"player_id": "P3", "name": "Anthony Davis", "team": 1610612764}])
    e = {x["player_id"]: x for x in r["events"]}
    assert e["P1"]["official"] and e["P1"]["date"] == "2026-12-16" and (e["P1"]["from_team"], e["P1"]["to_team"]) == (1610612746, 1610612743)
    assert e["P1"]["ref"].endswith("nuggets-acquire-rui-hachimura-derrick-jones-jr-and-kris-dunn")             # the release that was read
    other = TR.resolve(TR.parse(WIKI.replace("Kris Dunn", "Bruce Brown")), [{"player_id": "P1", "name": "Bruce Brown", "team": 1610612746}])["events"]
    x = {**other[0], "first_seen_at": "2026-12-16T20:00:00+00:00"}
    assert x["cited"] and not x["official"]                                       # a citation nobody opened moves no one ...
    assert set(TR.pending_trades([x], {"P1": 1610612746}, "2026-12-18")) == {"P1"}     # ... it only cautions him
    assert not TR.pending_trades([x], {"P1": 1610612743}, "2026-12-18") and not TR.pending_trades([x], {"P1": 1610612746}, "2027-02-01")
    assert e["P3"]["reported"] and not e["P3"]["official"] and e["P3"]["date"] is None
    assert [u["name"] for u in r["unresolved"]] == ["Draymond Green"]            # unknown name: reported, never guessed


# ------------------------------------------------------------------ availability evidence (fake store)
class Store:
    def __init__(self, box=None, inj=None, absence=None, played=False, submitted=False):
        self.box, self.inj, self.absence, self.played, self.submitted = box, inj, absence, played, submitted

    def q(self, sql, a=()):
        if "JOIN games g ON g.game_id=i.game_id" in sql:
            return [self.absence] if self.absence and self.absence["player_id"] == a[0] else []
        if "SELECT 1 FROM player_game_logs" in sql:
            return [1] if self.played else []
        if "FROM player_game_logs" in sql:
            return [self.box] if self.box else []
        if "injury_report_coverage" in sql:
            return [1] if self.submitted else []
        if "SELECT DISTINCT player_id" in sql or "roster_stints" in sql:
            return []
        if "source='nba_injury_report'" in sql:
            return [self.inj] if self.inj else []
        raise AssertionError(sql)

    def injury_state_asof(self, gid, as_of):
        return {}

    def latest_forecast(self, gid):
        return None


def _ctx(t, roster, five=None):
    return SimpleNamespace(team_id=t, roster=list(roster), statuses={}, out=set(), uncertain={}, minutes_caps={}, confirmed_starters=five)


G = {"game_id": "G1", "game_date_et": "2026-12-17", "tip_utc": "2026-12-18T01:00:00+00:00"}
ABS = {"player_id": "P9", "status": "OUT", "reason": "Injury/Illness-LeftKnee", "report_ts": "x", "observed_at": "x", "game_id": "G0", "game_date_et": "2026-12-15"}


def _run(store, events=(), home=None, away=None, as_of="2026-12-17T12:00:00+00:00", g=G):
    h, a = home or _ctx(1, ["P9", "P1"]), away or _ctx(2, ["P2"])
    return AV.make_availability_fn(store, list(events))(g, h, a, as_of), h, a


def test_last_official_absence_is_carried_until_the_new_report():
    out, h, _ = _run(Store(absence=ABS))
    assert [x["rule"] for x in out] == ["LAST_OFFICIAL_ABSENCE"] and h.statuses["P9"] is S.OUT and "P9" in h.out and "P1" not in h.out
    for st in (Store(absence=ABS, submitted=True), Store(absence=ABS, played=True), Store(absence={**ABS, "reason": "Rest"}),
               Store(absence={**ABS, "reason": "Injury/Illness-Illness"}), Store(absence={**ABS, "game_date_et": "2026-12-01"}),
               Store(absence={**ABS, "status": "QUESTIONABLE"})):
        assert _run(st)[0] == []
    assert _run(Store(absence=ABS), home=_ctx(1, ["P9"], five=["P1"]))[0] == []            # official five known


def _trade(**k):
    return {"kind": "TRADE", "date": "2026-12-16", "player_id": "P1", "from_team": 1, "to_team": 2, "official": True, "reported": False, "ref": "nba", **k}


def test_official_trade_moves_him_from_the_next_day_and_he_waits_one_more():
    st = Store(box={"team_id": 1, "game_date_et": "2026-12-15"})
    out, h, a = _run(st, [_trade()], home=_ctx(1, ["P1"]), away=_ctx(2, []))
    assert out[0]["rule"] == "TEAM_CHANGE" and "P1" not in h.roster and "P1" in a.roster and "P1" in a.out
    later = {**G, "game_date_et": "2026-12-19", "tip_utc": "2026-12-20T01:00:00+00:00"}
    _, _, a = _run(st, [_trade()], home=_ctx(1, ["P1"]), away=_ctx(2, []), as_of="2026-12-19T12:00:00+00:00", g=later)
    assert "P1" in a.roster and "P1" not in a.out


def test_reported_same_day_future_or_contradicted_trades_are_not_applied():
    st = Store(box={"team_id": 1, "game_date_et": "2026-12-15"})
    for e in (_trade(official=False, date=None, reported=True), _trade(date="2026-12-17"), _trade(date="2026-12-20"), _trade(from_team=3),
              _trade(first_seen_at="2026-12-17T20:00:00+00:00")):
        assert _run(st, [e], home=_ctx(1, ["P1"]), away=_ctx(2, []))[0] == []
    # a later box with another team wins over the trade
    assert _run(Store(box={"team_id": 1, "game_date_et": "2026-12-16"}), [_trade(date="2026-12-10")], home=_ctx(1, ["P1"]), away=_ctx(2, []))[0] == []


# ------------------------------------------------------------------ operations
def test_only_main_model_and_fallbacks_are_frozen():
    u = _load("scripts/ci/urgent.py", "urg56")
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert set(u.ACTIVE_SHADOWS) == {"STACK_V18B_ROLE", "STACK_V14_USAGE", "STACK_V17_BOX_VOLUME"}
    assert "active_shadows(freeze_order(SHADOWS))" in src
    assert 'MAIN_STACK: ["--availability-evidence"' in src and src.count("--availability-evidence") == 1      # never the Champion
    st = _load("scripts/ci/state_tool.py", "st56")
    assert not {f"shadow_{x}.db" for x in u.ACTIVE_SHADOWS} & st.RETIRED


def _tool(*a, **env):
    return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci", "state_tool.py"), *a], capture_output=True, text=True,
                          env={**{k: v for k, v in os.environ.items() if k not in ("ODDS_STATE_KEY", "STATE_SKIP_RETIRED")}, **env})


def test_retired_databases_stay_packed_and_nothing_is_lost(tmp_path):
    import sqlite3
    live = tmp_path / "data" / "live"
    live.mkdir(parents=True)
    for n in ("shadow_STACK_V3_SIGMA.db", "prospective.db"):
        c = sqlite3.connect(live / n)
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (7)")
        c.commit()
        c.close()
    d, b = str(tmp_path / "data"), str(tmp_path / "b.json")
    assert _tool("pack", d).returncode == 0
    part = live / "shadow_STACK_V3_SIGMA.db.gz.part00"
    raw = part.read_bytes()
    assert _tool("restore", d, STATE_SKIP_RETIRED="1").returncode == 0
    assert part.exists() and not (live / "shadow_STACK_V3_SIGMA.db").exists() and (live / "prospective.db").exists()
    assert _tool("baseline", d, b, STATE_SKIP_RETIRED="1").returncode == 0
    r = _tool("verify", d, b, STATE_SKIP_RETIRED="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _tool("pack", d, STATE_SKIP_RETIRED="1").returncode == 0 and part.read_bytes() == raw
    assert _tool("restore", d, STATE_SKIP_RETIRED="1").returncode == 0
    sqlite3.connect(live / "shadow_STACK_V3_SIGMA.db").execute("CREATE TABLE oops (x)").connection.close()      # a stray empty database
    assert _tool("pack", d, STATE_SKIP_RETIRED="1").returncode == 0 and part.read_bytes() == raw                 # never replaces it
    assert _tool("restore", d, STATE_SKIP_RETIRED="1").returncode == 0
    part.unlink()
    assert _tool("verify", d, b, STATE_SKIP_RETIRED="1").returncode != 0           # a lost chunk blocks the publication
    part.write_bytes(raw)
    assert _tool("restore", d).returncode == 0                                       # research still rebuilds it
    assert sqlite3.connect(live / "shadow_STACK_V3_SIGMA.db").execute("SELECT x FROM t").fetchone() == (7,)


def test_concluded_reports_are_not_recomputed(tmp_path):
    k = _load("scripts/ci/concluded.py", "con56")
    p = tmp_path / "r.json"
    for d, want in (({"status": "DOES_NOT_MEET_CRITERIA"}, True), ({"status": "PENDING"}, False), ({}, False),
                    ({"a": {"verdict": "FAIL"}, "b": {"verdict": "PENDING"}}, False), ({"a": {"verdict": {"X": "NOT_PASS"}}}, True)):
        p.write_text(json.dumps(d))
        assert k.concluded(str(p)) is want
    assert not k.concluded(str(tmp_path / "missing.json"))


def test_monitor_scores_an_integer_distribution():
    m = _load("scripts/eval/v56_monitor.py", "mon56")
    x = np.random.default_rng(0).poisson(8, 4000)
    counts = np.bincount(x)
    mean, med, crps, u, uu, in50, in80 = m.score(0, counts, 8.0)
    assert mean == pytest.approx(x.mean()) and med == np.median(x) and in50 and in80
    assert crps == pytest.approx(np.abs(x - 8).mean() - 0.5 * np.abs(x[:, None] - x[None, :]).mean(), abs=1e-6)
    s = np.array([m.score(0, counts, float(v))[3:5] for v in x])
    assert s[:, 0].mean() == pytest.approx(.5, abs=1e-6) and (s[:, 1].mean() - .25) * 12 == pytest.approx(1, abs=1e-6)     # calibrated


# ------------------------------------------------------------------ page
def test_props_explorer_shows_every_projection_with_an_explicit_market_state():
    for s in ("Proyección disponible", "Mercado vigente", "Sin cuota disponible", "Mercado cerrado o histórico", "all: true", "90 * 6e4", 'id="xm1"'):
        assert s in HTML, s
    assert "r.slice(0, 500)" not in HTML and "mks = F.m ? [F.m] : PX_MKTS" in HTML


def test_page_explains_changes_and_lists_teams():
    assert "Por qué cambió la proyección" in HTML and 'data-v="teams"' in HTML and "teams: viewTeams" in HTML
    assert "CC BY-SA 4.0" in HTML and "REFRESH_PENDING:" in HTML and "A_REFRESH_PENDING:" in HTML


def test_new_evidence_re_evaluates_the_game_once(tmp_path, monkeypatch):
    from nba_platform.db.store import Store as Db
    from nba_platform.pipeline.autopilot import Autopilot
    s = Db(str(tmp_path / "p.db"))
    s.upsert_game({"game_id": "G1", "season": "2026-27", "game_date_et": "2026-12-17", "tip_utc": "2026-12-18T01:00:00+00:00",
                   "home_team_id": 1, "away_team_id": 2, "status": 1})
    s.commit()
    g, now = s.q("SELECT * FROM games")[0], datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    adj = [{"rule": "LAST_OFFICIAL_ABSENCE", "player_id": "P9"}]
    ctx = {"v": "{}"}
    monkeypatch.setattr(s, "latest_forecast", lambda gid: {"created_at": "x", "context": ctx["v"]})
    ap = Autopilot(s, availability_fn=lambda *a: adj)
    assert ap.evidence_news(g, now)
    ctx["v"] = json.dumps({"availability_adjustments": adj})
    assert not ap.evidence_news(g, now)                                     # already used
    assert not Autopilot(s).evidence_news(g, now)                           # never the Champion


# ------------------------------------------------------------------ V57 starters: one more absence never benches a regular
def test_start_floor_keeps_a_regular_starter_and_leaves_the_champion_digest_alone():
    import pandas as pd
    from nba_platform.minutes.engine import MinutesConfig, MinutesEngine
    assert MinutesConfig(start_floor=False).digest() == MinutesConfig().digest() != MinutesConfig(start_floor=True).digest()
    rows, games = [], []
    for k in range(20):
        d, gid = f"2026-11-{k + 1:02d}", f"G{k}"
        games.append({"game_id": gid, "game_date_et": d, "home_team_id": 1, "away_team_id": 2, "home_score": 110, "away_score": 100 + k % 7, "periods": 4})
        for t in (1, 2):
            for i in range(9):
                p = f"T{t}P{i}"
                out = t == 1 and p == "T1P0" and k in (17, 18)                   # the star misses two games ...
                back = t == 1 and k in (17, 18)                                  # ... in which P1 came off the bench (just back)
                started = (i < 5 or (back and i in (5, 6))) and not out and not (back and i == 1)
                rows.append({"game_id": gid, "player_id": p, "team_id": t, "game_date_et": d, "started": int(started), "played": int(not out),
                             "minutes": 0 if out else 34 if started else 14, "not_playing_reason": "INACTIVE_INJURY" if out else None})
    L, G_ = pd.DataFrame(rows), pd.DataFrame(games)
    av = [f"T1P{i}" for i in range(1, 9)]
    old = MinutesEngine(L, G_, "2026-11-25").start_scores(1, av)
    new = MinutesEngine(L, G_, "2026-11-25", MinutesConfig(start_floor=True)).start_scores(1, av)
    assert old["T1P1"] < 0.5 <= new["T1P1"]
    assert all(new[p] == old[p] for p in ("T1P7", "T1P8"))


def test_a_change_of_settings_reaches_every_upcoming_game_once(tmp_path, monkeypatch):
    from nba_platform.db.store import Store as Db
    from nba_platform.minutes.engine import MinutesConfig
    from nba_platform.pipeline.autopilot import Autopilot
    s = Db(str(tmp_path / "p.db"))
    for i, tip in enumerate(("2026-12-18T01:00:00+00:00", "2026-12-19T01:00:00+00:00")):
        s.upsert_game({"game_id": f"G{i}", "season": "2026-27", "game_date_et": tip[:10], "tip_utc": tip, "home_team_id": 1, "away_team_id": 2, "status": 1})
    s.commit()
    g, now = s.q("SELECT * FROM games WHERE game_id='G1'")[0], datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    ctx = {"v": "{}"}
    monkeypatch.setattr(s, "latest_forecast", lambda gid: {"created_at": "x", "context": ctx["v"]})
    ap = Autopilot(s, cfg=MinutesConfig(start_floor=True), availability_fn=lambda *a: [])
    assert ap.config_news(g, now) and not Autopilot(s).config_news(g, now)              # main model only, never the Champion
    assert not ap.config_news(g, datetime(2026, 12, 18, 0, 45, tzinfo=timezone.utc))    # a game tips in 15 min: later
    s.log_job(f"G1:CONFIG:{ap.config_digest()}", "config", "OK")
    assert not ap.config_news(g, now)
    from nba_platform.sim.rates import RatesConfig
    assert Autopilot(s, cfg=ap.cfg, rates_cfg=RatesConfig(use_gamma=1.06), availability_fn=lambda *a: []).config_news(g, now)
    s.x("DELETE FROM job_runs")
    ctx["v"] = json.dumps({"minutes_cfg": ap.config_digest()})
    assert not ap.config_news(g, now)


# ------------------------------------------------------------------ V58 context: who takes the shots of a missing scorer
def test_missing_scorer_shifts_shots_to_high_usage_teammates_and_keeps_team_totals():
    from nba_platform.minutes.engine import MinutesEngine
    from nba_platform.sim.game_sim import GameSimulator, TeamInput
    from nba_platform.sim.rates import OpportunityRates, RatesConfig
    from tests.synthetic import make_league
    from tests.test_sim import add_box_stats
    assert RatesConfig(use_gamma=1.0, use_gamma_miss=0.0).digest() == RatesConfig().digest() != RatesConfig(use_gamma=1.06).digest()
    L, G_ = add_box_stats(*make_league()[:2])
    d = "2026-11-25"
    h, g = L[L.game_date_et < d], G_[G_.game_date_et < d]
    eng = MinutesEngine(h, g, d)
    t, o = sorted(eng.rot_players)[:2]
    roster = lambda x: sorted(eng._absent_scope(x))  # noqa: E731
    A, B = OpportunityRates(h, g, d), OpportunityRates(h, g, d, RatesConfig(use_gamma=1.06, use_gamma_miss=0.12))
    star = max(roster(t), key=lambda p: eng.rot_players[t].get(p, 0) * A.player(p)["use"])
    rest = [p for p in roster(t) if p != star]
    full, short = TeamInput(t, roster(t), roster(t)[:5]), TeamInput(t, rest, rest[:5])
    s = GameSimulator(eng, B, None)
    assert s.missing_usage(full) == 0 < s.missing_usage(short)
    use = np.array([0.15, 0.20, 0.30])
    share = lambda w: w[2] / w.sum()  # noqa: E731
    assert share(use) < share(s._use_weight(full, use)) < share(s._use_weight(short, use))      # sharper, and more so without him
    assert (GameSimulator(eng, A, None)._use_weight(short, use) == use).all()                     # every other model: unchanged
    opp = TeamInput(o, roster(o), roster(o)[:5])
    tot = [GameSimulator(eng, r, None).simulate(short, opp, n=1500, seed=3, anchor="bottom_up").home.stats["fga"].sum(1).mean() for r in (A, B)]
    assert abs(tot[0] - tot[1]) < 1.0
