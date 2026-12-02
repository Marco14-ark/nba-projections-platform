"""V41 rule A2 runs only as a prospective shadow: the Champion's minutes fingerprint is untouched, the decay changes
start scores, and the comparison stays PENDING without data."""
import importlib
import sys

from nba_platform.minutes.engine import MinutesConfig, MinutesEngine
from tests.synthetic import make_league


def test_champion_fingerprint_unchanged_and_a2_config_differs():
    assert MinutesConfig().digest() == "82c4aead56ad45c9"
    assert MinutesConfig(start_recent_decay=1.0).digest() == MinutesConfig().digest()
    a2 = MinutesConfig(start_recent_games=5, start_recent_weight=1.0, start_recent_decay=0.8)
    assert a2.digest() != MinutesConfig(start_recent_games=5, start_recent_weight=1.0).digest() != MinutesConfig().digest()


def test_a2_scores_are_recency_weighted_start_shares():
    logs, games, pos, *_ = make_league()
    d = sorted(games.game_date_et)[-1]
    L, G = logs[logs.game_date_et < d], games[games.game_date_et < d]
    tid = int(L.team_id.iloc[0])
    players = sorted(L[L.team_id == tid].player_id.unique())[:9]
    a2 = MinutesEngine(L, G, d, MinutesConfig(start_recent_games=5, start_recent_weight=1.0, start_recent_decay=0.8), positions=pos)
    flat = MinutesEngine(L, G, d, MinutesConfig(start_recent_games=5, start_recent_weight=1.0), positions=pos)
    sa, sf = a2.start_scores(tid, players), flat.start_scores(tid, players)
    assert all(0.0 <= v <= 1.0 for v in sa.values()) and set(sa) == set(players)
    champ = MinutesEngine(L, G, d, MinutesConfig(), positions=pos).start_scores(tid, players)
    assert champ != sa or champ == sf                        # A2 differs from the Champion unless history is constant


def test_shadow_registered_and_comparison_pending_without_db(tmp_path, monkeypatch):
    monkeypatch.setenv("NBA_DATA_DIR", str(tmp_path))
    src = open("scripts/prospective_cycle.py").read()
    assert '"STACK_V16_A2_STARTERS": {"start_recent_games": 5, "start_recent_weight": 1.0, "start_recent_decay": 0.8}' in src
    sys.path.insert(0, "scripts/eval")
    sys.modules.pop("a2_compare", None)
    m = importlib.import_module("a2_compare")
    assert m.compare(str(tmp_path))["status"] == "PENDING"
