"""M10 offline evaluation audit: recompute held-out pilot metrics from saved predictions.

Uses only the Python standard library so metric verification stays independent of the
scikit-learn training scripts and needs no ML runtime dependencies (NFR1, NFR7, H10).
"""

import argparse
import gzip
import json
import math
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, TypedDict

from backend.constants import MAX_FPR, MIN_BASELINE_DELTA, MIN_COVERAGE, MIN_F1_SCORE

DEFAULT_EXPERIMENT = Path("docs/CDs/MLReport/experiment")


class Prediction(TypedDict):
    label: Literal[0, 1]
    baseline: Literal[0, 1]
    outcome: Literal[0, 1, "abstain"]
    probability: float


class TextPrediction(Prediction):
    split: str
    source: str
    length: int


class ImagePrediction(Prediction):
    variant: str
    sha256: str


class Metrics(TypedDict):
    n: int
    assessed: int
    fp: int
    human_assessed: int
    human_total: int
    coverage: float
    macro_f1: float | None
    baseline_same_items_f1: float | None
    delta: float | None
    assessed_fpr: float | None
    all_item_fpr: float | None
    forced_macro_f1: float | None


def macro_f1(confusion: Counter[tuple[int, int]]) -> float | None:
    """Average the two class F1 scores, with zero for an absent class.

    Why: 2 * TP / (actual + predicted) is algebraically equal to 2PR / (P + R) without
    intermediate precision/recall divide-by-zero edge cases. Returns None if all abstained.
    """
    if not confusion:
        return None
    scores = []
    for label in (0, 1):
        correct = confusion[label, label]
        actual = sum(count for (truth, _), count in confusion.items() if truth == label)
        predicted = sum(count for (_, decision), count in confusion.items() if decision == label)
        scores.append(2 * correct / (actual + predicted) if actual + predicted else 0.0)
    return sum(scores) / len(scores)


def measure(rows: Sequence[Prediction]) -> Metrics:
    """Compute coverage, selective macro-F1, same-item baseline delta, and both FPRs.

    Why: grading the baseline on the exact same assessed subset prevents selective-F1
    gaming (NFR1), and reporting both assessed and all-eligible FPR exposes false flags
    hidden behind high abstention (H1).
    """
    if not rows:
        raise ValueError("No predictions for a recorded group.")
    assessed = [row for row in rows if row["outcome"] != "abstain"]
    assessed_counts = Counter((row["label"], int(row["outcome"])) for row in assessed)
    baseline = Counter((row["label"], row["baseline"]) for row in assessed)
    forced = Counter((row["label"], int(row["probability"] >= 0.5)) for row in rows)
    candidate_f1 = macro_f1(assessed_counts)
    baseline_f1 = macro_f1(baseline)
    false_flags = assessed_counts[0, 1]
    assessed_human = assessed_counts[0, 0] + false_flags
    eligible_human = sum(row["label"] == 0 for row in rows)
    return {
        "n": len(rows),
        "assessed": len(assessed),
        "fp": false_flags,
        "human_assessed": assessed_human,
        "human_total": eligible_human,
        "coverage": len(assessed) / len(rows),
        "macro_f1": candidate_f1,
        "baseline_same_items_f1": baseline_f1,
        "delta": candidate_f1 - baseline_f1
        if candidate_f1 is not None and baseline_f1 is not None
        else None,
        "assessed_fpr": false_flags / assessed_human if assessed_human else None,
        "all_item_fpr": false_flags / eligible_human if eligible_human else None,
        "forced_macro_f1": macro_f1(forced),
    }


def verify(name: str, rows: Sequence[Prediction], recorded: dict[str, object]) -> Metrics:
    """Recompute metrics for one slice and assert they match saved metrics.json values.

    Why: abs_tol=1e-12 matches VnV METRIC_EXPORT_TOLERANCE, tolerating float rounding
    between NumPy/scikit-learn and pure Python while catching any real drift (NFR7, H10).
    """
    measured = measure(rows)
    for field, actual in measured.items():
        saved = recorded[field]
        if actual is None and saved is None:
            continue
        if isinstance(actual, (int, float)) and isinstance(saved, (int, float)):
            if math.isclose(actual, saved, rel_tol=0, abs_tol=1e-12):
                continue
        raise ValueError(f"{name} {field} differs from the recorded value ({actual} vs {saved}).")
    return measured


def number(value: float | None, precision: str) -> str:
    """Format a metric value with the given precision, or 'undefined' when absent."""
    return "undefined" if value is None else format(value, precision)


def report(name: str, metrics: Metrics) -> str:
    """Format one slice's metrics and check all four SRS Table 6 numerical gates.

    Why: gates are imported from backend.constants so acceptance criteria cannot drift
    from NFR1 (F1 >= 0.80, delta >= +0.10, coverage >= 70%, both FPRs <= 10%).
    """
    f1, delta = metrics["macro_f1"], metrics["delta"]
    assessed_fpr, all_fpr = metrics["assessed_fpr"], metrics["all_item_fpr"]
    gates = (
        ("F1", f1 is not None and f1 >= MIN_F1_SCORE),
        ("baseline delta", delta is not None and delta >= MIN_BASELINE_DELTA),
        ("coverage", metrics["coverage"] >= MIN_COVERAGE),
        (
            "FPR",
            assessed_fpr is not None
            and all_fpr is not None
            and assessed_fpr <= MAX_FPR
            and all_fpr <= MAX_FPR,
        ),
    )
    missed = [label for label, met in gates if not met]
    gate_result = "Missed " + ", ".join(missed) if missed else "Met the numerical gates"
    return (
        f"{name}\n"
        f"  Assessed {metrics['assessed']}/{metrics['n']} ({metrics['coverage']:.1%})"
        f" | Abstained {metrics['n'] - metrics['assessed']}\n"
        f"  Assessed macro-F1 {number(f1, '.3f')}"
        f" | Same-item baseline {number(metrics['baseline_same_items_f1'], '.3f')}"
        f" | Delta {number(delta, '+.3f')}\n"
        f"  Assessed FPR {metrics['fp']}/{metrics['human_assessed']}"
        f" ({number(assessed_fpr, '.1%')})"
        f" | All-eligible FPR {metrics['fp']}/{metrics['human_total']}"
        f" ({number(all_fpr, '.1%')})\n"
        f"  {gate_result}"
    )


def audit(experiment: Path) -> str:
    """Replay saved text and image pilot predictions and return a verified audit report.

    Why: independently checks every split, text slice, and paired clean/JPEG-60 image
    set against the committed metrics.json artifacts before any detector can be promoted.
    """
    text_dir, image_dir = experiment / "text", experiment / "image"
    with gzip.open(text_dir / "predictions.json.gz", "rt", encoding="utf-8") as file:
        text_rows: list[TextPrediction] = json.load(file)
    with gzip.open(image_dir / "predictions.json.gz", "rt", encoding="utf-8") as file:
        image_rows: list[ImagePrediction] = json.load(file)
    text_saved = json.loads((text_dir / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    image_saved = json.loads((image_dir / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    lines = [
        "Verity Fall pilot metric audit",
        "Recomputed from saved held-out predictions using the standard library.",
        f"Targets | Macro-F1 >= {MIN_F1_SCORE:.2f} | Baseline delta >= {MIN_BASELINE_DELTA:+.2f}"
        f" | Coverage >= {MIN_COVERAGE:.1%} | FPR <= {MAX_FPR:.1%}",
    ]
    for split, name in (("test", "HC3 same-source"), ("held_domain", "HC3 held-out medicine")):
        rows = [row for row in text_rows if row["split"] == split]
        saved = text_saved[split]
        measured = verify(name, rows, saved)
        lines.append(report(name, measured))
        for source, source_saved in saved["slices"].items():
            if source == "150_to_299_chars":
                source_rows = [row for row in rows if row["length"] < 300]
            else:
                source_rows = [row for row in rows if row["source"] == source]
            source_metrics = verify(f"{name} / {source}", source_rows, source_saved)
            if source == "wiki_csai":
                lines.append(report("HC3 Wikipedia source slice", source_metrics))
        if split == "held_domain":
            human, total_human = measured["human_assessed"], measured["human_total"]
            generated = measured["assessed"] - human
            total_generated = measured["n"] - total_human
            lines.append(
                f"  Medicine coverage by label | Human {human / total_human:.1%}"
                f" | ChatGPT {generated / total_generated:.1%}"
            )

    clean = [row for row in image_rows if row["variant"] == "test"]
    jpeg = [row for row in image_rows if row["variant"] == "jpeg60"]
    # Verify exact item-for-item pairing so clean vs. JPEG-60 comparisons stay apples-to-apples.
    if Counter((row["sha256"], row["label"]) for row in clean) != Counter(
        (row["sha256"], row["label"]) for row in jpeg
    ):
        raise ValueError("Clean and JPEG-60 predictions do not contain matching labelled items.")
    clean_metrics = verify("Tiny-GenImage clean", clean, image_saved["test"])
    jpeg_metrics = verify("Tiny-GenImage JPEG-60", jpeg, image_saved["jpeg60"])
    lines.extend(
        (
            report("Tiny-GenImage clean", clean_metrics),
            report("Tiny-GenImage JPEG-60", jpeg_metrics),
            f"  JPEG-60 reuses the same {len(clean)} images"
            f" | Forced macro-F1 {number(clean_metrics['forced_macro_f1'], '.3f')}"
            f" to {number(jpeg_metrics['forced_macro_f1'], '.3f')}",
            "HC3 sources cannot establish a writer's first language.",
            "Recomputed metrics match the saved aggregates and text slices.",
        )
    )
    return "\n\n".join(lines)


def main() -> int:
    """CLI entry point (``verity-bench``): run the audit and return 0 on pass, 1 on error."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment-dir", type=Path, default=DEFAULT_EXPERIMENT)
    args = parser.parse_args()
    try:
        print(audit(args.experiment_dir))
    except (EOFError, KeyError, OSError, TypeError, ValueError) as error:
        print(f"Benchmark audit failed. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
