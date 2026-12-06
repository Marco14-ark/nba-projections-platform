"""V44 STACK_V17_BOX_VOLUME: verified box-score games feed ONLY the volume components; efficiency stays the champion's."""
import os
import sys

import numpy as np

from nba_platform.sim.rates import OpportunityRates, RatesConfig
from tests.test_v29_est_rates import D_, _league

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EFF = ["prim", "pct3", "pctrim", "pctmid", "pctft", "fta_trip", "n3", "nrim", "nmid", "nft"]
VOL = ["use", "f_fga", "f_tov", "f_trip", "p3", "oreb", "dreb", "ast"]


def _three():
    L, G = _league()
    return (OpportunityRates(L, G, D_), OpportunityRates(L, G, D_, RatesConfig(pbp_estimate=True)),
            OpportunityRates(L, G, D_, RatesConfig(box_volume=True)))


def test_champion_fingerprint_unchanged():
    assert RatesConfig().digest() == RatesConfig(box_volume=False).digest()
    assert RatesConfig(box_volume=True).digest() != RatesConfig().digest()
    assert RatesConfig(box_volume=True).digest() != RatesConfig(pbp_estimate=True).digest()


def test_efficiency_identical_to_champion_volume_identical_to_v15():
    c, e, v = _three()
    assert v.estimated_games and set(v.estimated_games) == set(e.estimated_games)
    ids = c.P.index
    np.testing.assert_allclose(v.P.loc[ids, EFF].to_numpy(float), c.P.loc[ids, EFF].to_numpy(float), rtol=1e-9)
    np.testing.assert_allclose(v.P.loc[e.P.index, VOL].to_numpy(float), e.P.loc[e.P.index, VOL].to_numpy(float), rtol=1e-9)
    for k in ("pct3", "pctrim", "pctmid", "pctft", "fta_trip", "prim"):
        assert abs(v.L[k] - c.L[k]) < 1e-12
    for k in ("use", "p3", "oreb", "dreb", "ast"):
        assert abs(v.L[k] - e.L[k]) < 1e-12
    # the volume components really move (otherwise the shadow would be pointless)
    assert not np.allclose(v.P.loc[ids, "use"].to_numpy(float), c.P.loc[ids, "use"].to_numpy(float))


def test_teams_league_environment_and_home_court():
    c, e, v = _three()
    for t in c.T:
        for k in ("d_pct3", "d_pctrim", "d_pctmid"):
            assert abs(v.T[t][k] - c.T[t][k]) < 1e-9, (t, k)
        for k in ("pace48", "kappa", "oreb_t", "dreb_t", "ast_t", "d_p3", "d_tov", "d_trip"):
            assert abs(v.T[t][k] - e.T[t][k]) < 1e-9, (t, k)
    assert abs(v.home_eff - c.home_eff) < 1e-12
    assert abs(v.env_eff - c.env_eff) < 1e-12
    assert abs(v.env_pace - e.env_pace) < 1e-12


def test_shadow_registered_with_box_volume_only():
    src = open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()
    assert '"STACK_V17_BOX_VOLUME": {}' in src and '"STACK_V17_BOX_VOLUME": {"box_volume": True}' in src
    sys.path.insert(0, os.path.join(ROOT, "scripts", "ci"))
    import urgent
    assert "STACK_V17_BOX_VOLUME" in urgent.PRIORITY_SHADOWS
