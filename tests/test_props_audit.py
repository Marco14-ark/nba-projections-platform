"""Props audit metrics: exact discrete CRPS, randomized PIT, game-clustered bootstrap. Synthetic numbers only."""
import importlib.util
import os

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_s = importlib.util.spec_from_file_location("audit", os.path.join(ROOT, "scripts", "eval", "props_audit.py"))
A = importlib.util.module_from_spec(_s)
_s.loader.exec_module(A)


def test_crps_matches_definition_and_point_mass():
    assert A.crps(10, [1], 10) == 0                              # perfect point forecast
    assert A.crps(10, [1], 13) == 3                              # point mass 3 away -> |error|
    rng = np.random.default_rng(1)
    x = rng.poisson(8, 20000); lo = x.min(); c = np.bincount(x - lo)
    y = 11
    brute = np.mean(np.abs(x - y)) - 0.5 * np.mean(np.abs(x[:4000, None] - x[None, :4000]))   # energy form
    assert abs(A.crps(int(lo), c.tolist(), y) - brute) < 0.05


def test_pit_uniform_when_calibrated():
    rng = np.random.default_rng(2)
    x = rng.poisson(6, 50000); lo = int(x.min()); c = np.bincount(x - lo).tolist()
    p = np.array([A.pit(lo, c, int(y)) for y in rng.poisson(6, 4000)])
    h = np.histogram(p, bins=10, range=(0, 1))[0] / len(p)
    assert np.all(np.abs(h - 0.1) < 0.025)


def test_cluster_bootstrap_ci_contains_mean_and_needs_games():
    per = {f"G{i}": [0.1 * ((i % 3) - 1), -0.05] for i in range(40)}
    lo, hi = A.boot_ci(per)
    m = np.mean([x for v in per.values() for x in v])
    assert lo <= m <= hi
    assert A.boot_ci({"G1": [1.0]}) == [None, None]
