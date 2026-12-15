"""M10 AI-generated text detector training & calibration CLI template (TODO(#117)).

Supports:
- ``--fast-baseline`` / ``--mode fast-baseline``: deterministic TF-IDF + L2 Logistic
  Regression smoke pipeline using ``benchmark.calibration`` on either a supplied JSONL
  corpus or an embedded deterministic synthetic corpus. Writes a SHA-256-verified
  ``thresholds.json`` artifact without committing raw model weights to git.
- ``--mode lora-finetune``: documented Rev 0 training stub for DeBERTa-v3-small /
  RoBERTa-base with LoRA adapters and false-positive-weighted loss across RAID, HC3,
  and ESL fairness slices (GitHub Issue #117).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline

from backend.constants import MAX_FPR, MIN_COVERAGE
from benchmark.calibration import (
    ThresholdProfile,
    ThresholdSelectionResult,
    apply_platt_calibrator,
    apply_temperature,
    compute_slice_metrics,
    fit_platt_calibrator,
    fit_temperature,
    select_abstention_thresholds,
)

DEFAULT_OUTPUT_DIR = Path("models/text_ai")
DEFAULT_SEED = 23
DEFAULT_MODEL_ID = "verity-text-ai-tfidf-lr-smoke"
DEFAULT_ARTIFACT_VERSION = "0.1.0-smoke"


@dataclass(frozen=True)
class TextExample:
    """Single labeled text item for train/calibration/validation splits."""

    text: str
    label: Literal[0, 1]
    split: Literal["train", "val"]


def _synthetic_smoke_corpus(seed: int = DEFAULT_SEED) -> list[TextExample]:
    """Generate a deterministic synthetic corpus for offline CI/smoke calibration."""
    rng = np.random.default_rng(seed)
    human_fragments = [
        "We met after the Tuesday lab to compare the sensor logs and patch the leaky gasket.",
        "Honestly I still think the bus schedule makes zero sense once winter snow hits campus.",
        "My grandmother baked sourdough every Sunday while the radio played local hockey games.",
        "After debugging the parser for two hours, I noticed a stray semicolon broke the loop.",
        "The trail beside the creek was muddy, so we turned back before reaching the old bridge.",
        "Our study group split the problem set and sketched state diagrams on a scratched board.",
        "Coffee from the corner shop tasted burnt today, though the muffin was still warm.",
        "I forgot my umbrella on the train and had to sprint three blocks through pouring rain.",
    ]
    ai_fragments = [
        "In conclusion, leveraging modern methodologies facilitates comprehensive optimization.",
        "Furthermore, this multifaceted framework seamlessly integrates scalable solutions.",
        "It is important to note that holistic strategies foster sustainable innovation.",
        "Moreover, systematic evaluation demonstrates significant improvements across domains.",
        "Additionally, the overarching paradigm underscores transformative potential in practice.",
        "Consequently, stakeholders can effectively navigate dynamic operational landscapes.",
        "Ultimately, adopting robust governance mechanisms ensures consistent quality outcomes.",
        "Notably, synergistic alignment empowers organizations to achieve strategic excellence.",
    ]
    ambiguous_fragments = [
        "The quarterly summary reviewed key milestones and outlined several practical updates.",
        "Recent field reports highlight steady progress alongside recurring scheduling delays.",
    ]

    examples: list[TextExample] = []
    splits: tuple[tuple[Literal["train", "val"], int], ...] = (("train", 40), ("val", 30))
    for split, per_class in splits:
        for _ in range(per_class):
            chosen_h = rng.choice(human_fragments, size=3, replace=True)
            extra = " " + str(rng.choice(ambiguous_fragments)) if float(rng.random()) < 0.15 else ""
            examples.append(
                TextExample(text=" ".join(str(x) for x in chosen_h) + extra, label=0, split=split)
            )
            chosen_a = rng.choice(ai_fragments, size=3, replace=True)
            extra_a = (
                " " + str(rng.choice(ambiguous_fragments)) if float(rng.random()) < 0.15 else ""
            )
            examples.append(
                TextExample(text=" ".join(str(x) for x in chosen_a) + extra_a, label=1, split=split)
            )
    return examples


def load_text_jsonl(path: Path, seed: int = DEFAULT_SEED) -> list[TextExample]:
    """Load labeled JSONL examples (``{"text": str, "label": 0|1, "split"?: "train"|"val"}``)."""
    rng = np.random.default_rng(seed)
    items: list[TextExample] = []
    with path.open(encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            record = json.loads(stripped)
            text = record.get("text")
            label = record.get("label")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{path}:{line_no}: 'text' must be a non-empty string.")
            if label not in (0, 1):
                raise ValueError(f"{path}:{line_no}: 'label' must be 0 or 1.")
            raw_split = record.get("split")
            if raw_split in ("train", "val"):
                split: Literal["train", "val"] = raw_split
            else:
                split = "val" if float(rng.random()) < 0.30 else "train"
            items.append(TextExample(text=text, label=label, split=split))
    if not items:
        raise ValueError(f"{path}: JSONL file contained no usable examples.")
    return items


def run_fast_baseline(
    *,
    output_dir: Path,
    input_path: Path | None = None,
    seed: int = DEFAULT_SEED,
    artifact_version: str = DEFAULT_ARTIFACT_VERSION,
    max_fpr: float = MAX_FPR,
    min_coverage: float = MIN_COVERAGE,
) -> tuple[ThresholdProfile, ThresholdSelectionResult]:
    """Train a deterministic TF-IDF + LR smoke model and export a verified ``ThresholdProfile``."""
    examples = (
        load_text_jsonl(input_path, seed=seed)
        if input_path is not None
        else _synthetic_smoke_corpus(seed=seed)
    )
    train_items = [ex for ex in examples if ex.split == "train"]
    val_items = [ex for ex in examples if ex.split == "val"]
    if not train_items or not val_items:
        raise ValueError("Both 'train' and 'val' splits must be non-empty.")

    train_texts = [ex.text for ex in train_items]
    train_y = np.array([ex.label for ex in train_items], dtype=np.int64)
    val_texts = [ex.text for ex in val_items]
    val_y = np.array([ex.label for ex in val_items], dtype=np.int64)

    pipeline: Pipeline = make_pipeline(
        TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            min_df=1,
            max_features=20_000,
            sublinear_tf=True,
        ),
        LogisticRegression(solver="lbfgs", max_iter=1000, random_state=seed),
    )
    pipeline.fit(train_texts, train_y)

    # Fit scalar temperature and Platt calibrator on validation decision scores for smoke flow.
    val_logits = np.asarray(pipeline.decision_function(val_texts), dtype=np.float64)
    temperature = fit_temperature(val_logits, val_y)
    platt = fit_platt_calibrator(val_logits, val_y)
    temp_probs = apply_temperature(val_logits, temperature)
    platt_probs = apply_platt_calibrator(platt, val_logits)

    # Compare both calibrators by ECE/Brier and select abstention thresholds on temperature probs.
    selection = select_abstention_thresholds(
        temp_probs,
        val_y,
        max_fpr=max_fpr,
        min_coverage=min_coverage,
    )
    platt_metrics = compute_slice_metrics(val_y, platt_probs, selection.tau_low, selection.tau_high)

    validation_metrics: dict[str, Any] = {
        **selection.metrics,
        "feasible": selection.feasible,
        "platt_ece": platt_metrics["ece"],
        "platt_brier": platt_metrics["brier"],
        "seed": seed,
        "source": str(input_path) if input_path is not None else "synthetic_smoke",
    }

    profile = ThresholdProfile(
        model_id=DEFAULT_MODEL_ID,
        task="ai_text",
        artifact_version=artifact_version,
        tau_low=selection.tau_low,
        tau_high=selection.tau_high,
        temperature=temperature,
        validation_metrics=validation_metrics,
        known_slice_limitations=(
            "Fast TF-IDF smoke artifact for scaffolding verification only; not production-gated.",
            "TODO(#117): evaluate ESL (non-native English), RAID, and HC3 held-domain slices.",
        ),
    )
    profile.save(output_dir / "thresholds.json")
    return profile, selection


def run_lora_finetune_stub(args: argparse.Namespace) -> int:
    """Documented Rev 0 fine-tuning entry point stub (TODO(#117)).

    Planned implementation in GitHub Issue #117:
    - Backbones: ``microsoft/deberta-v3-small`` or ``roberta-base`` with LoRA adapters.
    - Loss: false-positive-weighted BCE / focal loss targeting ``MAX_FPR <= 0.10`` (H1, NFR1).
    - Data & fairness slices: RAID, HC3 (domain-held-out splits), and ESL writer slices
      (NFR10) with near-duplicate screening and disjoint train/calibrate/val/test partitions.
    - Calibration & artifact export: temperature/Platt scaling + validation-only
      ``select_abstention_thresholds`` writing ``models/text_ai/thresholds.json``.
    """
    raise NotImplementedError(
        "TODO(#117): --mode lora-finetune (DeBERTa-v3-small/RoBERTa-base + FP-weighted loss "
        "on RAID/HC3/ESL slices) is scheduled for Issue #117. "
        f"Use --fast-baseline for the deterministic smoke flow (output_dir={args.output_dir})."
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for AI-text detector training."""
    parser = argparse.ArgumentParser(
        prog="train_text_ai",
        description="M10 AI-text detector training & calibration CLI template (TODO(#117)).",
    )
    parser.add_argument(
        "--mode",
        choices=("fast-baseline", "lora-finetune"),
        default="fast-baseline",
        help="Training workflow mode (default: fast-baseline).",
    )
    parser.add_argument(
        "--fast-baseline",
        action="store_true",
        help="Shortcut for --mode fast-baseline (deterministic TF-IDF + calibrated LR smoke flow).",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Optional JSONL corpus path; uses deterministic synthetic smoke data when omitted.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Artifact directory for thresholds.json (default: {DEFAULT_OUTPUT_DIR}).",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Random seed (default: 23).")
    parser.add_argument(
        "--artifact-version",
        type=str,
        default=DEFAULT_ARTIFACT_VERSION,
        help=f"Artifact version tag (default: {DEFAULT_ARTIFACT_VERSION}).",
    )
    parser.add_argument(
        "--max-fpr",
        type=float,
        default=MAX_FPR,
        help=f"Maximum allowed validation FPR (default: {MAX_FPR}).",
    )
    parser.add_argument(
        "--min-coverage",
        type=float,
        default=MIN_COVERAGE,
        help=f"Minimum required validation coverage (default: {MIN_COVERAGE}).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning 0 on success, 2 on unimplemented stub mode."""
    parser = build_parser()
    args = parser.parse_args(argv)
    mode = "fast-baseline" if args.fast_baseline else args.mode

    if mode == "lora-finetune":
        try:
            return run_lora_finetune_stub(args)
        except NotImplementedError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    profile, selection = run_fast_baseline(
        output_dir=args.output_dir,
        input_path=args.input,
        seed=args.seed,
        artifact_version=args.artifact_version,
        max_fpr=args.max_fpr,
        min_coverage=args.min_coverage,
    )
    summary = {
        "artifact": str(args.output_dir / "thresholds.json"),
        "model_id": profile.model_id,
        "task": profile.task,
        "tau_low": profile.tau_low,
        "tau_high": profile.tau_high,
        "temperature": round(profile.temperature, 6),
        "feasible": selection.feasible,
        "coverage": selection.metrics["coverage"],
        "macro_f1": selection.metrics["macro_f1"],
        "assessed_fpr": selection.metrics["assessed_fpr"],
        "sha256": profile.sha256,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
