"""M10 Fraud & Scam Risk (Option A) training & calibration CLI template (TODO(#118)).

Supports:
- ``--fast-baseline`` / ``--mode fast-baseline``: deterministic TF-IDF (text + optional
  privacy-safe ``page_hostname`` feature) + L2 Logistic Regression smoke pipeline using
  ``benchmark.calibration``. Writes a SHA-256-verified ``thresholds.json`` artifact.
- ``--mode finetune``: documented Rev 0 training stub for Fraud Option A (selected webpage
  text + embedded URLs + optional user-consented bare hostname only; never full URL,
  query strings, or cookies) with non-accusatory framing per FR5/SR2 (GitHub Issue #118).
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

DEFAULT_OUTPUT_DIR = Path("models/fraud")
DEFAULT_SEED = 23
DEFAULT_MODEL_ID = "verity-fraud-option-a-tfidf-lr-smoke"
DEFAULT_ARTIFACT_VERSION = "0.1.0-smoke"


@dataclass(frozen=True)
class FraudExample:
    """Single labeled Fraud Option A item (selected text + optional bare hostname)."""

    text: str
    label: Literal[0, 1]
    split: Literal["train", "val"]
    page_hostname: str | None = None


def format_option_a_input(text: str, page_hostname: str | None = None) -> str:
    """Combine selected text with an optional bare hostname feature token.

    Why: Fraud Option A permits only the bare hostname (no scheme, path, query, or cookies)
    when explicitly consented by the user; absent hostnames stay omitted cleanly.
    """
    if page_hostname:
        clean_host = page_hostname.strip().lower()
        return f"__host__:{clean_host} {text}"
    return text


def _synthetic_fraud_corpus(seed: int = DEFAULT_SEED) -> list[FraudExample]:
    """Generate a deterministic synthetic Fraud Option A smoke corpus."""
    rng = np.random.default_rng(seed)
    benign_templates = [
        (
            "Your monthly library statement is ready to view at your convenience. "
            "No action is required if you have already returned your borrowed books.",
            "library.example.org",
        ),
        (
            "Reminder: the department seminar starts at 2:30 PM in the engineering atrium. "
            "Slides will be posted on the course portal after the talk.",
            "engineering.example.edu",
        ),
        (
            "Thank you for your order. Standard ground shipping usually arrives within "
            "five business days and you can review receipts in your account history.",
            "shop.example.com",
        ),
        (
            "Maintenance notice: the building elevator will undergo routine inspection "
            "Thursday morning between 8:00 AM and 10:00 AM.",
            None,
        ),
    ]
    fraud_templates = [
        (
            "URGENT ACCOUNT SUSPENSION: Verify your banking password and wire a refundable "
            "security deposit within 30 minutes or your funds will be permanently locked.",
            "secure-bank-verify-login.example.invalid",
        ),
        (
            "Congratulations! You won an unclaimed crypto giveaway. Send gift card codes "
            "or wallet seed phrase immediately to claim your guaranteed payout.",
            "claim-bonus-now.example.invalid",
        ),
        (
            "FINAL NOTICE: Customs fee overdue for your parcel. Click the link below and "
            "enter your credit card PIN and SIN to avoid immediate arrest warrant.",
            "parcel-urgent-fee.example.invalid",
        ),
        (
            "Act immediately to unlock your suspended payroll account by confirming your "
            "one-time passcode and recovery credentials right now.",
            None,
        ),
    ]

    examples: list[FraudExample] = []
    splits: tuple[tuple[Literal["train", "val"], int], ...] = (("train", 40), ("val", 30))
    for split, per_class in splits:
        for _ in range(per_class):
            b_idx = int(rng.integers(0, len(benign_templates)))
            b_text, b_host = benign_templates[b_idx]
            examples.append(
                FraudExample(
                    text=f"{b_text} Ref #{int(rng.integers(100, 999))}.",
                    label=0,
                    split=split,
                    page_hostname=b_host,
                )
            )
            f_idx = int(rng.integers(0, len(fraud_templates)))
            f_text, f_host = fraud_templates[f_idx]
            examples.append(
                FraudExample(
                    text=f"{f_text} Case #{int(rng.integers(100, 999))}.",
                    label=1,
                    split=split,
                    page_hostname=f_host,
                )
            )
    return examples


def load_fraud_jsonl(path: Path, seed: int = DEFAULT_SEED) -> list[FraudExample]:
    """Load Fraud Option A JSONL rows (text, label, optional page_hostname, split)."""
    rng = np.random.default_rng(seed)
    items: list[FraudExample] = []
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
            hostname = record.get("page_hostname")
            if hostname is not None and not isinstance(hostname, str):
                raise ValueError(f"{path}:{line_no}: 'page_hostname' must be a string or null.")
            raw_split = record.get("split")
            if raw_split in ("train", "val"):
                split: Literal["train", "val"] = raw_split
            else:
                split = "val" if float(rng.random()) < 0.30 else "train"
            items.append(FraudExample(text=text, label=label, split=split, page_hostname=hostname))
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
    """Train a deterministic Fraud Option A smoke model and write ``thresholds.json``."""
    examples = (
        load_fraud_jsonl(input_path, seed=seed)
        if input_path is not None
        else _synthetic_fraud_corpus(seed=seed)
    )
    train_items = [ex for ex in examples if ex.split == "train"]
    val_items = [ex for ex in examples if ex.split == "val"]
    if not train_items or not val_items:
        raise ValueError("Both 'train' and 'val' splits must be non-empty.")

    train_docs = [format_option_a_input(ex.text, ex.page_hostname) for ex in train_items]
    train_y = np.array([ex.label for ex in train_items], dtype=np.int64)
    val_docs = [format_option_a_input(ex.text, ex.page_hostname) for ex in val_items]
    val_y = np.array([ex.label for ex in val_items], dtype=np.int64)

    pipeline: Pipeline = make_pipeline(
        TfidfVectorizer(
            analyzer="word",
            ngram_range=(1, 2),
            min_df=1,
            max_features=20_000,
            sublinear_tf=True,
        ),
        LogisticRegression(solver="lbfgs", max_iter=1000, random_state=seed),
    )
    pipeline.fit(train_docs, train_y)

    val_logits = np.asarray(pipeline.decision_function(val_docs), dtype=np.float64)
    temperature = fit_temperature(val_logits, val_y)
    platt = fit_platt_calibrator(val_logits, val_y)
    temp_probs = apply_temperature(val_logits, temperature)
    platt_probs = apply_platt_calibrator(platt, val_logits)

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
        "option_a_hostname_features": True,
        "source": str(input_path) if input_path is not None else "synthetic_smoke",
    }

    profile = ThresholdProfile(
        model_id=DEFAULT_MODEL_ID,
        task="fraud_risk",
        artifact_version=artifact_version,
        tau_low=selection.tau_low,
        tau_high=selection.tau_high,
        temperature=temperature,
        validation_metrics=validation_metrics,
        known_slice_limitations=(
            "Fast TF-IDF smoke artifact for scaffolding verification only; not production-gated.",
            "TODO(#118): evaluate benign security alerts, urgent notices, and missing hostnames.",
            "FR5/SR2: fraud-risk signals never prove fraud or guarantee legitimacy.",
        ),
    )
    profile.save(output_dir / "thresholds.json")
    return profile, selection


def run_finetune_stub(args: argparse.Namespace) -> int:
    """Documented Rev 0 Fraud Option A fine-tuning stub (TODO(#118)).

    Planned implementation in GitHub Issue #118:
    - Option A feature scope: user-selected webpage text + embedded URLs + optional
      user-consented bare ``page_hostname`` only (never full URL, query parameters,
      cookies, or browsing history).
    - Model & loss: lightweight pretrained text encoder + structured hostname/URL risk
      features with false-positive-weighted loss targeting ``MAX_FPR <= 0.10`` on benign
      urgent/transactional slices (H1, FR5, SR2).
    - Calibration & artifact export: validation-only temperature/Platt calibration +
      ``select_abstention_thresholds`` writing ``models/fraud/thresholds.json``.
    """
    raise NotImplementedError(
        "TODO(#118): --mode finetune (Fraud Option A: selected text + embedded URLs + "
        "optional bare hostname features) is scheduled for Issue #118. "
        f"Use --fast-baseline for the deterministic smoke flow (output_dir={args.output_dir})."
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for Fraud Option A detector training."""
    parser = argparse.ArgumentParser(
        prog="train_fraud",
        description="M10 Fraud Option A detector training & calibration CLI template (TODO(#118)).",
    )
    parser.add_argument(
        "--mode",
        choices=("fast-baseline", "finetune"),
        default="fast-baseline",
        help="Training workflow mode (default: fast-baseline).",
    )
    parser.add_argument(
        "--fast-baseline",
        action="store_true",
        help="Shortcut for --mode fast-baseline (deterministic Option A TF-IDF + LR smoke flow).",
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

    if mode == "finetune":
        try:
            return run_finetune_stub(args)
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
