"""V39: conditional notices name only doubtful players whose absence moves projections; nothing in the frozen scenarios changes."""
from nba_platform.reliability.scenario_impact import scenario_impact


def _pl(pid, lb, pts, mins):
    return {"player_id": pid, "scenario": lb, "markets": {"PTS": {"mean": pts}}, "minutes": {"mean": mins}}


def test_impact_is_the_largest_teammate_swing_between_plays_and_out():
    pscen = {"A": {"conditions": {"X": "PLAYS"}}, "B": {"conditions": {"X": "OUT"}}}
    players = {i: p for i, p in enumerate([_pl("X", "A", 12.0, 24.0), _pl("T1", "A", 20.0, 34.0), _pl("T1", "B", 22.4, 36.0),
                                            _pl("T2", "A", 8.0, 20.0), _pl("T2", "B", 8.3, 21.0)])}
    o = scenario_impact(pscen, ["A", "B"], players)
    assert o == [{"player_id": "X", "player": "X", "proj_min": 24.0, "max_swing_pts": 2.4, "swing_player": "T1", "significant": True}]


def test_low_minutes_doubt_without_swing_is_not_significant():
    pscen = {"A": {"conditions": {"Y": "PLAYS"}}, "B": {"conditions": {"Y": "OUT"}}}
    players = {i: p for i, p in enumerate([_pl("Y", "A", 2.0, 6.0), _pl("T1", "A", 20.0, 34.0), _pl("T1", "B", 20.3, 34.5)])}
    o = scenario_impact(pscen, ["A", "B"], players)
    assert o[0]["significant"] is False and o[0]["max_swing_pts"] == 0.3


def test_two_doubts_use_only_pairs_differing_in_one_player():
    c = lambda x, y: {"conditions": {"X": x, "Y": y}}
    pscen = {"PP": c("PLAYS", "PLAYS"), "PO": c("PLAYS", "OUT"), "OP": c("OUT", "PLAYS"), "OO": c("OUT", "OUT")}
    pts = {"PP": 20, "PO": 20.2, "OP": 23, "OO": 23.5}
    players = {i: _pl("T", lb, v, 30) for i, (lb, v) in enumerate(pts.items())}
    players.update({10: _pl("X", "PP", 15, 30), 11: _pl("X", "PO", 15, 30), 12: _pl("Y", "PP", 3, 8), 13: _pl("Y", "OP", 3, 8)})
    o = {r["player_id"]: r for r in scenario_impact(pscen, list(pscen), players)}
    assert o["X"]["max_swing_pts"] == 3.3 and o["X"]["significant"]        # OO vs PO: 23.5 - 20.2
    assert o["Y"]["max_swing_pts"] == 0.5 and not o["Y"]["significant"]    # OP vs OO: 23.5 - 23


def test_v40_error_decomposition_counterfactuals():
    from nba_platform.results.three_way import _decompose, _decomposition_report
    pj = {("P", "MIN"): (30.0,), ("P", "PTS"): (20.0,), ("P", "FGA"): (15.0,), ("P", "FTA"): (5.0,)}
    st = {"minutes": "PT36M00.00S", "points": 30, "fieldGoalsAttempted": 22, "freeThrowsAttempted": 5}
    r = _decompose(pj, "P", st)
    assert r["cf_min"] == 24.0                                    # 20 x 36/30: minutes right, rates as projected
    assert round(r["cf_vol"], 2) == round(20 * (22 + 2.2) / (15 + 2.2), 2)
    rep = _decomposition_report({"CHAMPION": [("G", r)]}, big=6.0)["CHAMPION"]
    assert rep["mae_pts"] == 10.0 and rep["mae_if_minutes_exact"] == 6.0
    assert rep["big_errors"]["dominant_component"] == {"VOLUME": 1}   # 24 -> 28.1 is the largest step
