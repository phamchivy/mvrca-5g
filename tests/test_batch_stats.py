"""Intervals of the batch summary (tools/run_batch.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from run_batch import mean_ci, wilson


def test_bootstrap_interval_stays_within_observed_values() -> None:
    mostly_zero = [0.0] * 26 + [30_000.0, 80_000.0, 120_000.0, 150_000.0]
    m, lo, hi = mean_ci(mostly_zero)
    assert lo >= 0.0 and lo < m < hi <= max(mostly_zero)
    assert mean_ci(mostly_zero) == (m, lo, hi)  # seeded: same table every time
    assert mean_ci([3.0] * 10) == (3.0, 3.0, 3.0)


def test_wilson_interval_of_rates() -> None:
    lo, hi = wilson(30, 30)
    assert hi == 1.0 and 0.88 < lo < 0.89
    assert wilson(0, 30)[0] == 0.0
