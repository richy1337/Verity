"""Unit tests for M10 calibration, slice metrics, threshold selection, and training templates."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss

from backend.constants import MAX_FPR, MIN_COVERAGE
from benchmark import train_fraud, train_text_ai
from benchmark.calibration import (
    ArtifactIntegrityError,
    ThresholdProfile,
    apply_platt_calibrator,
    apply_temperature,
    compute_slice_metrics,
    expected_calibration_error,
    fit_platt_calibrator,
    fit_temperature,
    select_abstention_thresholds,
)
from benchmark.cli import Prediction, measure


class TestThresholdProfile:
    """Verify ThresholdProfile invariants, JSON round-trip, and SHA-256 tamper detection."""

    def _sample_profile(self) -> ThresholdProfile:
        return ThresholdProfile(
            model_id="verity-text-ai-v1",
            task="ai_text",
            artifact_version="1.0.0",
            tau_low=0.30,
            tau_high=0.74,
            temperature=1.25,
            validation_metrics={"macro_f1": 0.91, "coverage": 0.84, "assessed_fpr": 0.04},
            known_slice_limitations=("ESL subgroup requires dedicated audit.",),
        )

    def test_save_load_round_trip(self, tmp_path: Path) -> None:
        profile = self._sample_profile()
        assert len(profile.sha256) == 64
        assert profile.verify_sha256()

        target = tmp_path / "text_ai" / "thresholds.json"
        profile.save(target)
        loaded = ThresholdProfile.load(target)

        assert loaded == profile
        assert loaded.verify_sha256()
        assert loaded.task == "ai_text"
        assert loaded.known_slice_limitations == ("ESL subgroup requires dedicated audit.",)

    @pytest.mark.parametrize(
        ("field_name", "mutated_value"),
        [
            ("tau_high", 0.55),
            ("tau_low", 0.45),
            ("temperature", 0.9),
            ("model_id", "tampered-model"),
            ("validation_metrics", {"macro_f1": 0.99}),
            ("known_slice_limitations", []),
        ],
    )
    def test_load_detects_field_tampering(
        self, tmp_path: Path, field_name: str, mutated_value: object
    ) -> None:
        target = tmp_path / "thresholds.json"
        self._sample_profile().save(target)

        data = json.loads(target.read_text(encoding="utf-8"))
        data[field_name] = mutated_value
        target.write_text(json.dumps(data), encoding="utf-8")

        with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
            ThresholdProfile.load(target)

    def test_load_rejects_missing_sha256_or_extra_fields(self, tmp_path: Path) -> None:
        target = tmp_path / "thresholds.json"
        self._sample_profile().save(target)

        data = json.loads(target.read_text(encoding="utf-8"))
        del data["sha256"]
        target.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ArtifactIntegrityError, match="schema mismatch"):
            ThresholdProfile.load(target)

        self._sample_profile().save(target)
        data = json.loads(target.read_text(encoding="utf-8"))
        data["injected"] = True
        target.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ArtifactIntegrityError, match="schema mismatch"):
            ThresholdProfile.load(target)

    def test_save_refuses_mismatched_sha256(self, tmp_path: Path) -> None:
        bad = ThresholdProfile(
            model_id="m",
            task="fraud_risk",
            artifact_version="0.1.0",
            tau_low=0.3,
            tau_high=0.7,
            temperature=1.0,
            validation_metrics={},
            sha256="0" * 64,
        )
        assert not bad.verify_sha256()
        with pytest.raises(ArtifactIntegrityError):
            bad.save(tmp_path / "bad.json")

    @pytest.mark.parametrize(
        ("tau_low", "tau_high", "temperature"),
        [
            (0.6, 0.8, 1.0),
            (0.2, 0.4, 1.0),
            (-0.1, 0.8, 1.0),
            (0.2, 1.1, 1.0),
            (0.2, 0.8, 0.0),
            (0.2, 0.8, -1.0),
        ],
    )
    def test_invalid_profile_invariants_raise(
        self, tau_low: float, tau_high: float, temperature: float
    ) -> None:
        with pytest.raises(ValueError):
            ThresholdProfile(
                model_id="m",
                task="ai_text",
                artifact_version="0.1.0",
                tau_low=tau_low,
                tau_high=tau_high,
                temperature=temperature,
                validation_metrics={},
            )


class TestCalibrationHelpers:
    """Verify Platt scaling, temperature scaling, and Expected Calibration Error."""

    def test_ece_bounds_and_extremes(self) -> None:
        y_perfect = np.array([0, 0, 1, 1])
        p_perfect = np.array([0.0, 0.0, 1.0, 1.0])
        assert math.isclose(expected_calibration_error(y_perfect, p_perfect), 0.0, abs_tol=1e-12)

        p_inverted = np.array([1.0, 1.0, 0.0, 0.0])
        assert math.isclose(expected_calibration_error(y_perfect, p_inverted), 1.0, abs_tol=1e-12)

        rng = np.random.default_rng(7)
        y_rand = rng.integers(0, 2, size=200)
        p_rand = rng.random(size=200)
        ece = expected_calibration_error(y_rand, p_rand, n_bins=10)
        assert 0.0 <= ece <= 1.0

    def test_ece_invalid_inputs(self) -> None:
        with pytest.raises(ValueError):
            expected_calibration_error([0, 1], [0.2, 0.8], n_bins=0)
        with pytest.raises(ValueError):
            expected_calibration_error([0, 1], [-0.1, 0.8])
        with pytest.raises(ValueError):
            expected_calibration_error([0, 1], [0.2, 1.2])

    def test_fit_platt_calibrator_orders_probabilities(self) -> None:
        rng = np.random.default_rng(11)
        scores = np.concatenate([rng.normal(-2.0, 0.7, 100), rng.normal(2.0, 0.7, 100)])
        labels = np.array([0] * 100 + [1] * 100)

        calibrator = fit_platt_calibrator(scores, labels)
        assert isinstance(calibrator, LogisticRegression)

        probs = apply_platt_calibrator(calibrator, scores)
        assert probs.shape == scores.shape
        assert np.all((probs >= 0.0) & (probs <= 1.0))
        assert float(np.mean(probs[labels == 1])) > 0.85
        assert float(np.mean(probs[labels == 0])) < 0.15

    def test_fit_temperature_corrects_overconfident_logits(self) -> None:
        rng = np.random.default_rng(23)
        true_logits = rng.normal(0.0, 1.5, size=500)
        true_probs = 1.0 / (1.0 + np.exp(-true_logits))
        labels = (rng.random(size=500) < true_probs).astype(int)

        overconfident_logits = true_logits * 4.0
        uncalibrated_probs = apply_temperature(overconfident_logits, 1.0)
        temperature = fit_temperature(overconfident_logits, labels)
        calibrated_probs = apply_temperature(overconfident_logits, temperature)

        assert temperature > 1.5
        assert brier_score_loss(labels, calibrated_probs) < brier_score_loss(
            labels, uncalibrated_probs
        )
        assert expected_calibration_error(labels, calibrated_probs) < expected_calibration_error(
            labels, uncalibrated_probs
        )


class TestSliceMetricsAndThresholdSelection:
    """Verify slice metric formulas and validation-only abstention threshold grid search."""

    def test_slice_metrics_match_stdlib_cli_measure(self) -> None:
        labels = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
        probs = [0.05, 0.12, 0.22, 0.58, 0.82, 0.18, 0.48, 0.75, 0.88, 0.96]
        baseline = [0, 0, 1, 0, 1, 1, 1, 0, 1, 1]
        tau_low, tau_high = 0.30, 0.70

        metrics = compute_slice_metrics(labels, probs, tau_low, tau_high, baseline_preds=baseline)

        rows: list[Prediction] = []
        for y, p, b in zip(labels, probs, baseline, strict=True):
            outcome = 1 if p >= tau_high else (0 if p <= tau_low else "abstain")
            rows.append(
                {
                    "label": 1 if y == 1 else 0,
                    "baseline": 1 if b == 1 else 0,
                    "outcome": outcome,
                    "probability": p,
                }
            )
        cli_metrics = measure(rows)

        for key in ("macro_f1", "coverage", "assessed_fpr", "all_item_fpr", "forced_macro_f1"):
            val = metrics[key]
            ref = cli_metrics[key]
            assert val is not None and ref is not None
            assert math.isclose(float(val), float(ref), abs_tol=1e-12)

        # SRS S.9.2: abstentions reduce full_population_macro_f1 below selective macro_f1.
        assert metrics["macro_f1"] is not None
        assert metrics["full_population_macro_f1"] < metrics["macro_f1"]
        assert metrics["roc_auc"] is not None and 0.0 <= metrics["roc_auc"] <= 1.0
        assert 0.0 <= metrics["brier"] <= 1.0
        assert 0.0 <= metrics["ece"] <= 1.0
        assert metrics["delta"] is not None
        assert metrics["relative_error_reduction"] is not None

    def test_ceiling_aware_relative_error_reduction(self) -> None:
        # 20 items: candidate gets 19/20 right; strong baseline gets 18/20 right (> 0.90 ceiling).
        labels = [0] * 10 + [1] * 10
        probs = [0.05] * 9 + [0.95] + [0.95] * 10  # 1 FP -> F1 ~ 0.94987
        baseline = [0] * 8 + [1, 1] + [1] * 10  # 2 FP -> F1 ~ 0.89899

        metrics = compute_slice_metrics(labels, probs, 0.5, 0.5, baseline_preds=baseline)
        assert metrics["macro_f1"] is not None
        assert metrics["baseline_macro_f1"] is not None
        assert metrics["delta"] is not None
        assert metrics["relative_error_reduction"] is not None
        expected_rer = (metrics["macro_f1"] - metrics["baseline_macro_f1"]) / (
            1.0 - metrics["baseline_macro_f1"]
        )
        assert math.isclose(metrics["relative_error_reduction"], expected_rer, abs_tol=1e-12)
        assert metrics["relative_error_reduction"] > 0.45

        # Perfect baseline (error == 0) yields relative_error_reduction = None.
        perfect_base_metrics = compute_slice_metrics(labels, probs, 0.5, 0.5, baseline_preds=labels)
        assert perfect_base_metrics["relative_error_reduction"] is None

    def test_all_abstained_slice_metrics_are_safe(self) -> None:
        metrics = compute_slice_metrics([0, 0, 1, 1], [0.4, 0.5, 0.5, 0.6], 0.1, 0.9)
        assert metrics["assessed"] == 0
        assert metrics["coverage"] == 0.0
        assert metrics["macro_f1"] is None
        assert metrics["assessed_fpr"] is None
        assert metrics["all_item_fpr"] == 0.0
        assert metrics["full_population_macro_f1"] == 0.0

    def test_select_abstention_thresholds_enforces_fpr_and_coverage(self) -> None:
        # Authentic items include a cluster around 0.55-0.65 that would violate MAX_FPR at tau=0.50.
        neg_probs = [0.05] * 36 + [0.58] * 12 + [0.92] * 2  # 50 negatives (28% FPR at 0.50)
        pos_probs = [0.10] * 2 + [0.62] * 4 + [0.90] * 44  # 50 positives
        probs = np.array(neg_probs + pos_probs, dtype=np.float64)
        labels = np.array([0] * 50 + [1] * 50, dtype=np.int64)

        result = select_abstention_thresholds(
            probs, labels, max_fpr=MAX_FPR, min_coverage=MIN_COVERAGE, step=0.02
        )

        assert result.feasible is True
        assert 0.0 <= result.tau_low <= 0.5 <= result.tau_high <= 1.0
        assert result.tau_high > 0.58  # Must raise upper threshold to abstain on 0.58 negatives.
        assert result.metrics["coverage"] >= MIN_COVERAGE
        assert result.metrics["assessed_fpr"] is not None
        assert result.metrics["all_item_fpr"] is not None
        assert result.metrics["assessed_fpr"] <= MAX_FPR
        assert result.metrics["all_item_fpr"] <= MAX_FPR

        # Deterministic across repeated calls.
        repeat = select_abstention_thresholds(
            probs, labels, max_fpr=MAX_FPR, min_coverage=MIN_COVERAGE, step=0.02
        )
        assert repeat == result

    def test_select_abstention_thresholds_infeasible_fallback(self) -> None:
        # Negatives all score high (0.95) and positives score low (0.05) -> impossible to meet FPR.
        probs = np.array([0.95] * 30 + [0.05] * 30, dtype=np.float64)
        labels = np.array([0] * 30 + [1] * 30, dtype=np.int64)

        result = select_abstention_thresholds(
            probs, labels, max_fpr=MAX_FPR, min_coverage=MIN_COVERAGE, step=0.05
        )

        assert result.feasible is False
        assert 0.0 <= result.tau_low <= 0.5 <= result.tau_high <= 1.0
        assert result.metrics["coverage"] >= MIN_COVERAGE
        assert "No threshold pair satisfied" in result.reason

    def test_select_abstention_thresholds_invalid_inputs(self) -> None:
        with pytest.raises(ValueError):
            select_abstention_thresholds([0.2, 0.8], [0, 0])  # single class
        with pytest.raises(ValueError):
            select_abstention_thresholds([0.2, 0.8], [0, 1], step=0.0)
        with pytest.raises(ValueError):
            select_abstention_thresholds([0.2, 0.8], [0, 1], min_coverage=0.0)


class TestTrainingCLITemplates:
    """Smoke-test train_text_ai.py and train_fraud.py CLI flags and artifact output."""

    def test_train_text_ai_help(self) -> None:
        with pytest.raises(SystemExit) as exc_info:
            train_text_ai.main(["--help"])
        assert exc_info.value.code == 0

    def test_train_fraud_help(self) -> None:
        with pytest.raises(SystemExit) as exc_info:
            train_fraud.main(["--help"])
        assert exc_info.value.code == 0

    def test_train_text_ai_fast_baseline_smoke(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out_dir = tmp_path / "text_ai"
        code = train_text_ai.main(["--fast-baseline", "--output-dir", str(out_dir), "--seed", "23"])
        assert code == 0

        stdout_data = json.loads(capsys.readouterr().out)
        assert stdout_data["task"] == "ai_text"

        artifact_path = out_dir / "thresholds.json"
        profile = ThresholdProfile.load(artifact_path)
        assert profile.task == "ai_text"
        assert profile.verify_sha256()
        assert profile.sha256 == stdout_data["sha256"]
        assert 0.0 <= profile.tau_low <= 0.5 <= profile.tau_high <= 1.0

    def test_train_fraud_fast_baseline_smoke(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out_dir = tmp_path / "fraud"
        code = train_fraud.main(["--fast-baseline", "--output-dir", str(out_dir), "--seed", "23"])
        assert code == 0

        stdout_data = json.loads(capsys.readouterr().out)
        assert stdout_data["task"] == "fraud_risk"

        artifact_path = out_dir / "thresholds.json"
        profile = ThresholdProfile.load(artifact_path)
        assert profile.task == "fraud_risk"
        assert profile.verify_sha256()
        assert profile.validation_metrics["option_a_hostname_features"] is True

    def test_train_templates_accept_custom_jsonl(self, tmp_path: Path) -> None:
        text_jsonl = tmp_path / "text.jsonl"
        fraud_jsonl = tmp_path / "fraud.jsonl"
        text_rows = []
        fraud_rows = []
        for idx in range(24):
            split = "train" if idx < 16 else "val"
            text_rows.append(
                json.dumps(
                    {
                        "text": f"Casual human diary note about biking home on day {idx}.",
                        "label": 0,
                        "split": split,
                    }
                )
            )
            text_rows.append(
                json.dumps(
                    {
                        "text": f"Furthermore, synergistic paradigms optimize outcome {idx}.",
                        "label": 1,
                        "split": split,
                    }
                )
            )
            fraud_rows.append(
                json.dumps(
                    {
                        "text": f"Standard campus library reminder for return item {idx}.",
                        "label": 0,
                        "split": split,
                        "page_hostname": "library.example.edu",
                    }
                )
            )
            fraud_rows.append(
                json.dumps(
                    {
                        "text": f"URGENT wire gift card PIN now to avoid account lock {idx}.",
                        "label": 1,
                        "split": split,
                        "page_hostname": "urgent-verify.example.invalid",
                    }
                )
            )
        text_jsonl.write_text("\n".join(text_rows) + "\n", encoding="utf-8")
        fraud_jsonl.write_text("\n".join(fraud_rows) + "\n", encoding="utf-8")

        t_profile, _ = train_text_ai.run_fast_baseline(
            output_dir=tmp_path / "out_text", input_path=text_jsonl, seed=23
        )
        f_profile, _ = train_fraud.run_fast_baseline(
            output_dir=tmp_path / "out_fraud", input_path=fraud_jsonl, seed=23
        )
        assert ThresholdProfile.load(tmp_path / "out_text" / "thresholds.json") == t_profile
        assert ThresholdProfile.load(tmp_path / "out_fraud" / "thresholds.json") == f_profile

    def test_stub_modes_return_nonzero_with_issue_reference(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert train_text_ai.main(["--mode", "lora-finetune"]) == 2
        assert "TODO(#117)" in capsys.readouterr().err

        assert train_fraud.main(["--mode", "finetune"]) == 2
        assert "TODO(#118)" in capsys.readouterr().err
