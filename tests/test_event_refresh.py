"""EVENT refresh: only a changed official injury status set (after the last snapshot/check) triggers re-evaluation."""
from datetime import datetime, timedelta, timezone

from nba_platform.db.store import Store
from nba_platform.pipeline.autopilot import Autopilot


def _store(tmp_path):
    s = Store(str(tmp_path / "p.db"))
    s.upsert_game({"game_id": "G1", "season": "2026-27", "game_date_et": "2026-11-29", "tip_utc": "2026-11-30T00:00:00+00:00",
                   "home_team_id": 1, "away_team_id": 2, "status": 1})
    s.commit()
    return s


def _obs(s, pid, status, at):
    s.x("INSERT INTO injury_status(player_id, team_id, game_id, status, origin, source, observed_at) VALUES (?,?,?,?,?,?,?)",
        (pid, 1, "G1", status, "OFFICIAL", "nba_injury_report", at))
    s.commit()


def test_republished_same_report_is_not_news_but_a_change_is(tmp_path, monkeypatch):
    s = _store(tmp_path)
    ap = Autopilot(s)
    now = datetime(2026, 11, 29, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(s, "latest_forecast", lambda gid: {"created_at": "2026-11-29T18:00:00+00:00"})
    _obs(s, "P1", "QUESTIONABLE", "2026-11-29T17:00:00+00:00")
    assert not ap.injury_news("G1", now)                                   # nothing after the snapshot
    _obs(s, "P1", "QUESTIONABLE", "2026-11-29T19:00:00+00:00")
    assert not ap.injury_news("G1", now)                                   # same status re-published
    _obs(s, "P1", "OUT", "2026-11-29T19:30:00+00:00")
    assert ap.injury_news("G1", now)                                       # ruled out after the snapshot
    _obs(s, "P2", "OUT", "2026-11-29T21:00:00+00:00")
    assert ap.injury_news("G1", now + timedelta(hours=2))                  # new player listed


def test_recheck_after_12h_without_any_evaluation(tmp_path, monkeypatch):
    s = _store(tmp_path)
    ap = Autopilot(s)
    monkeypatch.setattr(s, "latest_forecast", lambda gid: {"created_at": "2026-11-28T02:00:00+00:00"})
    assert not ap.needs_recheck("G1", datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc))   # 8 h old
    assert ap.needs_recheck("G1", datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc))       # 13 h old, never re-checked
    s.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", ("G1:RECHECK:x", "refresh:G1", "2026-11-28T14:00:00+00:00",
                                                        "2026-11-28T14:00:00+00:00", "SKIPPED", "RECHECK"))
    s.commit()
    assert not ap.needs_recheck("G1", datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc))   # re-checked 1 h ago
    monkeypatch.setattr(s, "latest_forecast", lambda gid: None)
    assert not ap.needs_recheck("G1", datetime(2026, 11, 30, tzinfo=timezone.utc))          # no snapshot: INITIAL path, not recheck


def test_failed_event_attempt_does_not_consume_the_news(tmp_path, monkeypatch):
    s = _store(tmp_path)
    ap = Autopilot(s)
    now = datetime(2026, 11, 29, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(s, "latest_forecast", lambda gid: {"created_at": "2026-11-29T18:00:00+00:00"})
    _obs(s, "P1", "OUT", "2026-11-29T19:00:00+00:00")
    s.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", ("G1:EVENT:a", "refresh:G1", "2026-11-29T19:30:00+00:00",
                                                        "2026-11-29T19:30:01+00:00", "FAILED", "ValueError()"))
    s.commit()
    assert ap.injury_news("G1", now)                                       # failed attempt: still news, retry
    s.x("INSERT INTO job_runs VALUES (?,?,?,?,?,?)", ("G1:EVENT:b", "refresh:G1", "2026-11-29T19:45:00+00:00",
                                                        "2026-11-29T19:45:01+00:00", "SKIPPED", "EVENT"))
    s.commit()
    assert not ap.injury_news("G1", now)                                   # evaluated (no change): consumed
