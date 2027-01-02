"""V60: pregame-box team evidence, people who are not players in the play-by-play, heartbeat of the timer."""
import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd

from nba_platform.core.enums import AvailabilityStatus as S
from nba_platform.pipeline import availability as AV
from nba_platform.sources.cdn_jsonl import only_players

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
G = {"game_id": "G1", "game_date_et": "2026-12-27", "tip_utc": "2026-12-28T00:00:00+00:00", "home_team_id": 1, "away_team_id": 2}


class Store:
    def __init__(self, inj=None, adj=None):
        self.inj, self.adj = inj or {}, adj

    def q(self, sql, a=()):
        return []

    def injury_state_asof(self, gid, as_of):
        return {p: {"status": s} for p, s in self.inj.items()}

    def latest_forecast(self, gid):
        return {"context": json.dumps({"availability_adjustments": self.adj})} if self.adj else None


def _ctx(t, roster, out=()):
    return SimpleNamespace(team_id=t, roster=list(roster), statuses={p: S.OUT for p in out}, out=set(out), uncertain={}, minutes_caps={}, confirmed_starters=None)


def _box(home, away, starters=5):
    side = lambda t, ps: {"teamId": t, "players": [{"personId": p, "status": "INACTIVE" if p < 0 else "ACTIVE", "starter": "1" if i < starters else "0"}  # noqa: E731
                                                   for i, p in enumerate(ps)]}
    for ps in (home, away):
        assert len(ps) >= 8
    return {"G1": {"homeTeam": side(1, home), "awayTeam": side(2, away)}, "G2": "NOT_POSTED"}


H, A = list(range(1, 10)), list(range(21, 30))
R = lambda ids: [f"P{i}" for i in ids]  # noqa: E731


def _run(store, box, h, a, events=()):
    return AV.make_availability_fn(store, list(events), AV.pregame_lists(box))(G, h, a, "2026-12-27T23:50:00+00:00")


def test_the_official_pregame_list_is_the_team():
    h, a = _ctx(1, R(H[:-1]) + ["P99", "P98"], out=["P98"]), _ctx(2, R(A))
    out = _run(Store(), _box(H, A), h, a)
    assert "P9" in h.roster and "P9" not in h.out                       # new signing with no report line
    assert "P99" not in h.roster and "P98" in h.out                     # not listed: cannot play; an OUT player stays as he was
    assert [(x["player_id"], x["from_team"], x["to_team"], x["source"]) for x in out] == [("P9", None, 1, "PREGAME_BOX"), ("P99", 1, None, "PREGAME_BOX")]


def test_box_without_starters_or_same_list_changes_nothing():
    for box in (_box(H, A, starters=4), _box(H, A), {}):
        r = R(H[:-1]) if box and sum(p["starter"] == "1" for p in box["G1"]["homeTeam"]["players"]) < 5 else R(H)
        h, a = _ctx(1, r), _ctx(2, R(A))
        assert _run(Store(), box, h, a) == [] and h.roster == r


def test_official_out_still_rules_and_the_evidence_survives_a_failed_capture():
    h, a = _ctx(1, R(H[:-1])), _ctx(2, R(A))
    _run(Store(inj={"P9": "OUT"}), _box(H, A), h, a)
    assert "P9" in h.out and h.statuses["P9"] is S.OUT
    adj = [{"rule": "TEAM_CHANGE", "player_id": "P9", "from_team": None, "to_team": 1, "source": "PREGAME_BOX"},
           {"rule": "TEAM_CHANGE", "player_id": "P99", "from_team": 1, "to_team": None, "source": "PREGAME_BOX"}]
    h = _ctx(1, R(H[:-1]) + ["P99"])
    out = _run(Store(adj=adj), {}, h, _ctx(2, R(A)))
    assert "P9" in h.roster and "P99" not in h.roster and {x["player_id"] for x in out} == {"P9", "P99"}


def test_people_outside_the_box_are_not_players():
    box = {"homeTeam": {"players": [{"personId": 1}]}, "awayTeam": {"players": [{"personId": 2}]}}
    df = pd.DataFrame({c: [1.0, 777.0, 2.0] for c in ("personId", "assistPersonId", "stealPersonId", "blockPersonId", "foulDrawnPersonId")})
    df["teamId"] = [10, 10, 20]
    got = only_players(df, box)
    assert got.personId.tolist() == [1, 0, 2] and got.teamId.tolist() == [10, 10, 20]


def test_timer_heartbeat_closes_the_gap_without_touching_the_windows():
    sp = importlib.util.spec_from_file_location("nw", os.path.join(ROOT, "scripts", "ci", "next_window.py"))
    nw = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(nw)
    now = datetime(2027, 1, 1, 9, 40, tzinfo=timezone.utc)
    sl = {"generated_at": (now - timedelta(minutes=5)).isoformat()}
    m = lambda x: timedelta(minutes=x)  # noqa: E731
    assert nw.heartbeat(sl, now, None) == now + m(45) == nw.heartbeat(sl, now, now + m(360))
    assert nw.heartbeat(sl, now, now + m(56)) is None and nw.heartbeat(sl, now, now + m(8)) is None
    # a timer re-armed by the cron does not postpone it, and a stale page does not make it loop
    assert nw.heartbeat(sl, now + m(30), None) == now + m(45)
    assert nw.heartbeat({"generated_at": (now - m(600)).isoformat()}, now, None) == now + m(15)
    assert nw.heartbeat({}, now, None) == now + m(50)


def test_runs_never_overlap_and_the_heartbeat_yields_to_a_live_cycle():
    wf = lambda n: open(os.path.join(ROOT, ".github", "workflows", n), encoding="utf-8").read()  # noqa: E731
    for n in ("nba-cycle", "pregame-fast", "maintenance"):
        t = wf(n + ".yml")
        assert f"group: {n}" in t and "cancel-in-progress: false" in t and "cancel-in-progress: true" not in t
    t = wf("window-timer.yml")
    assert "group: window-timer" in t and t.index("heartbeat not needed") < t.index("nba-cycle.yml/dispatches")
    # the same window is not fired twice while its cycle is live; a finished cycle does not block a retry
    assert t.index("heartbeat not needed") < t.index("window already covered") < t.index("nba-cycle.yml/dispatches")
    assert '.status!=\\"completed\\")]|length") || d=0' in t
