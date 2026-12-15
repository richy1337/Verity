"""M10 offline evaluation tests: metric formulas, stale-value detection, and pilot replay."""

from pathlib import Path

import pytest

from benchmark.cli import DEFAULT_EXPERIMENT, Prediction, audit, measure, verify


def test_matching_baseline_rows_and_fpr_denominators() -> None:
    """Verify same-item baseline delta, both FPR denominators, and stale-metric rejection.

    Why: guards against selective-F1 baseline mismatch and silent metrics.json drift (NFR1, H10).
    """
    rows: list[Prediction] = [
        {"label": 0, "baseline": 0, "outcome": 1, "probability": 0.9},
        {"label": 1, "baseline": 1, "outcome": 1, "probability": 0.9},
        {"label": 0, "baseline": 1, "outcome": "abstain", "probability": 0.5},
    ]

    metrics = measure(rows)
    assert metrics["coverage"] == 2 / 3
    assert metrics["macro_f1"] == 1 / 3
    assert metrics["baseline_same_items_f1"] == 1
    assert metrics["delta"] == pytest.approx(-2 / 3)
    assert metrics["assessed_fpr"] == 1
    assert metrics["all_item_fpr"] == 1 / 2

    stale = dict(metrics)
    stale["all_item_fpr"] = 1
    with pytest.raises(ValueError, match="all_item_fpr differs"):
        verify("Example", rows, stale)


def test_committed_pilot_artifacts_reproduce() -> None:
    """Replaying committed Fall pilot predictions reproduces every aggregate and slice metric.

    Why: locks NFR7 reproducibility on every CI run without requiring ML packages.
    """
    root = Path(__file__).resolve().parents[2]
    report = audit(root / DEFAULT_EXPERIMENT)
    assert "HC3 Wikipedia source slice" in report
    assert "5/27 (18.5%)" in report
    assert "Human 67.4% | ChatGPT 99.6%" in report
    assert "JPEG-60 reuses the same 64 images" in report
