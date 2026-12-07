"""V47 accuracy diagnosis: exact CRPS / PIT of stored Monte Carlo counts and the Shapley error split."""
import importlib.util
import os

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("v47", os.path.join(ROOT, "scripts", "eval", "v47_accuracy.py"))
V = importlib.util.module_from_spec(spec); spec.loader.exec_module(V)


def test_crps_matches_definition_and_pit():
    counts = [1, 2, 4, 2, 1]                      # values 10..14
    lo, y = 10, 12
    samples = np.repeat(np.arange(10, 15), counts)
    # CRPS = E|X - y| - 0.5 E|X - X'|
    ref = np.abs(samples - y).mean() - 0.5 * np.abs(samples[:, None] - samples[None, :]).mean()
    c, pit = V.crps_pit(lo, counts, y)
    assert abs(c - ref) < 1e-9
    assert abs(pit - 0.5) < 1e-9                  # symmetric distribution, y at the median
    c_out, pit_out = V.crps_pit(lo, counts, 30)   # outcome far above the support
    assert pit_out == 1.0 and c_out > c


def test_shapley_split_is_exact():
    f = lambda d: d["MINUTES"] * d["VOLUME"] * d["EFFICIENCY"]  # noqa: E731
    pred, real = {"MINUTES": 30, "VOLUME": .5, "EFFICIENCY": 1.2}, {"MINUTES": 24, "VOLUME": .45, "EFFICIENCY": 1.0}
    s = V.shapley(pred, real, f)
    assert abs(sum(s.values()) - (f(pred) - f(real)) ** 2) < 1e-9
    s2 = V.shapley({"MINUTES": 30, "RATE": .5}, {"MINUTES": 30, "RATE": .4}, lambda d: d["MINUTES"] * d["RATE"])
    assert abs(s2["MINUTES"]) < 1e-12              # right minutes -> the whole error is the rate's


def test_box_possessions():
    t = {"statistics": {"fieldGoalsAttempted": 88, "freeThrowsAttempted": 25, "reboundsOffensive": 10, "turnovers": 14}}
    assert abs(V.box_poss(t) - (88 + 11 - 10 + 14)) < 1e-9
