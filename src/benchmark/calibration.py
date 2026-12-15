"""M10 standalone probability calibration, slice metrics, and abstention-threshold selection.

Implements validation-only calibration (Platt scaling and temperature scaling), Expected
Calibration Error (ECE), SRS/NFR1 slice metrics with ceiling-aware baseline gain,
deterministic abstention-threshold grid search enforcing MAX_FPR and MIN_COVERAGE, and
integrity-verified ``ThresholdProfile`` serialization (GitHub Issue #120 S-15).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.optimize import minimize_scalar
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, confusion_matrix, f1_score, roc_auc_score

from backend.constants import MAX_FPR, MIN_COVERAGE

TaskName = Literal["ai_text", "fraud_risk"]
_VALID_TASKS: frozenset[str] = frozenset({"ai_text", "fraud_risk"})
_PROFILE_FIELDS: frozenset[str] = frozenset(
    {
        "model_id",
        "task",
        "artifact_version",
        "tau_low",
        "tau_high",
        "temperature",
        "validation_metrics",
        "known_slice_limitations",
        "sha256",
    }
)


class ArtifactIntegrityError(ValueError):
    """Raised when a threshold artifact fails SHA-256 integrity or schema verification."""


class SliceMetrics(TypedDict):
    """Comprehensive selective, full-population, calibration, and baseline slice metrics."""

    n: int
    assessed: int
    abstained: int
    tp: int
    fp: int
    tn: int
    fn: int
    human_assessed: int
    human_total: int
    tau_low: float
    tau_high: float
    macro_f1: float | None
    coverage: float
    assessed_fpr: float | None
    all_item_fpr: float | None
    forced_macro_f1: float
    full_population_macro_f1: float
    roc_auc: float | None
    brier: float
    ece: float
    baseline_macro_f1: float | None
    delta: float | None
    relative_error_reduction: float | None


@dataclass(frozen=True)
class ThresholdSelectionResult:
    """Output of validation-only abstention threshold grid search."""

    tau_low: float
    tau_high: float
    feasible: bool
    metrics: SliceMetrics
    reason: str


def _canonical_sha256(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest over a JSON-serializable payload dict."""
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_threshold_pair(tau_low: float, tau_high: float) -> None:
    if not (math.isfinite(tau_low) and math.isfinite(tau_high)):
        raise ValueError("tau_low and tau_high must be finite floats.")
    if not (0.0 <= tau_low <= 0.5 <= tau_high <= 1.0):
        raise ValueError(
            f"Thresholds must satisfy 0.0 <= tau_low <= 0.5 <= tau_high <= 1.0; "
            f"got tau_low={tau_low}, tau_high={tau_high}."
        )


def _as_binary_labels(values: ArrayLike, name: str = "y_true") -> NDArray[np.int64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError(f"{name} must be a non-empty 1D array.")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values.")
    if not np.all((arr == 0.0) | (arr == 1.0)):
        raise ValueError(f"{name} must contain only binary labels 0 or 1.")
    return arr.astype(np.int64)


def _as_probabilities(values: ArrayLike, name: str = "y_prob") -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError(f"{name} must be a non-empty 1D array.")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite probabilities.")
    if np.any((arr < 0.0) | (arr > 1.0)):
        raise ValueError(f"{name} values must lie within [0.0, 1.0].")
    return arr


def _as_finite_1d(values: ArrayLike, name: str) -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError(f"{name} must be a non-empty 1D array.")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values.")
    return arr


def _sigmoid(logits: NDArray[np.float64]) -> NDArray[np.float64]:
    """Numerically stable elementwise logistic sigmoid."""
    clipped = np.clip(logits, -500.0, 500.0)
    return 1.0 / (1.0 + np.exp(-clipped))


@dataclass(frozen=True)
class ThresholdProfile:
    """Frozen, SHA-256-verified calibration and abstention threshold artifact."""

    model_id: str
    task: TaskName
    artifact_version: str
    tau_low: float
    tau_high: float
    temperature: float
    validation_metrics: dict[str, Any]
    known_slice_limitations: tuple[str, ...] = field(default_factory=tuple)
    sha256: str = ""

    def __post_init__(self) -> None:
        if not self.model_id or not isinstance(self.model_id, str):
            raise ValueError("model_id must be a non-empty string.")
        if self.task not in _VALID_TASKS:
            raise ValueError(f"task must be one of {sorted(_VALID_TASKS)}; got {self.task!r}.")
        if not self.artifact_version or not isinstance(self.artifact_version, str):
            raise ValueError("artifact_version must be a non-empty string.")
        _validate_threshold_pair(self.tau_low, self.tau_high)
        if not math.isfinite(self.temperature) or self.temperature <= 0.0:
            raise ValueError(f"temperature must be finite and > 0; got {self.temperature}.")
        if not isinstance(self.validation_metrics, dict):
            raise ValueError("validation_metrics must be a dict.")
        limitations = tuple(str(item) for item in self.known_slice_limitations)
        object.__setattr__(self, "known_slice_limitations", limitations)
        if self.sha256 == "":
            object.__setattr__(self, "sha256", self.compute_sha256())

    def payload_dict(self) -> dict[str, Any]:
        """Return the canonical JSON-serializable body excluding ``sha256``."""
        return {
            "model_id": self.model_id,
            "task": self.task,
            "artifact_version": self.artifact_version,
            "tau_low": float(self.tau_low),
            "tau_high": float(self.tau_high),
            "temperature": float(self.temperature),
            "validation_metrics": dict(self.validation_metrics),
            "known_slice_limitations": list(self.known_slice_limitations),
        }

    def compute_sha256(self) -> str:
        """Compute canonical SHA-256 digest over all fields except ``sha256``."""
        return _canonical_sha256(self.payload_dict())

    def verify_sha256(self) -> bool:
        """Return True iff ``self.sha256`` matches the canonical digest."""
        if not isinstance(self.sha256, str) or len(self.sha256) != 64:
            return False
        return hmac.compare_digest(self.sha256, self.compute_sha256())

    def to_dict(self) -> dict[str, Any]:
        """Return full JSON-serializable dictionary including ``sha256``."""
        return {**self.payload_dict(), "sha256": self.sha256}

    def save(self, path: Path) -> Path:
        """Verify integrity and write the profile to ``path`` as canonical UTF-8 JSON."""
        if not self.verify_sha256():
            raise ArtifactIntegrityError(
                "Refusing to save ThresholdProfile with mismatched sha256 digest."
            )
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(self.to_dict(), indent=2, sort_keys=True, ensure_ascii=True)
        target.write_text(f"{serialized}\n", encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: Path) -> ThresholdProfile:
        """Load a ``ThresholdProfile`` JSON artifact and enforce SHA-256 integrity."""
        source = Path(path)
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactIntegrityError(
                f"Failed to read threshold artifact {source}: {exc}"
            ) from exc

        if not isinstance(raw, dict):
            raise ArtifactIntegrityError("Threshold artifact JSON root must be an object.")

        missing = _PROFILE_FIELDS - set(raw.keys())
        extra = set(raw.keys()) - _PROFILE_FIELDS
        if missing or extra:
            raise ArtifactIntegrityError(
                "Threshold artifact schema mismatch "
                f"(missing={sorted(missing)}, extra={sorted(extra)})."
            )

        recorded_sha = raw["sha256"]
        if not isinstance(recorded_sha, str) or len(recorded_sha) != 64:
            raise ArtifactIntegrityError(
                "Threshold artifact sha256 must be a 64-character hex string."
            )

        body = {key: value for key, value in raw.items() if key != "sha256"}
        expected_sha = _canonical_sha256(body)
        if not hmac.compare_digest(recorded_sha, expected_sha):
            raise ArtifactIntegrityError(
                f"Threshold artifact SHA-256 mismatch for {source}: "
                f"recorded {recorded_sha[:12]}... != computed {expected_sha[:12]}..."
            )

        task = raw["task"]
        if task not in _VALID_TASKS:
            raise ArtifactIntegrityError(f"Unsupported task {task!r} in threshold artifact.")

        limitations = raw["known_slice_limitations"]
        if not isinstance(limitations, list) or not all(
            isinstance(item, str) for item in limitations
        ):
            raise ArtifactIntegrityError("known_slice_limitations must be a list of strings.")

        validation_metrics = raw["validation_metrics"]
        if not isinstance(validation_metrics, dict):
            raise ArtifactIntegrityError("validation_metrics must be a JSON object.")

        return cls(
            model_id=str(raw["model_id"]),
            task=cast(TaskName, task),
            artifact_version=str(raw["artifact_version"]),
            tau_low=float(raw["tau_low"]),
            tau_high=float(raw["tau_high"]),
            temperature=float(raw["temperature"]),
            validation_metrics=dict(validation_metrics),
            known_slice_limitations=tuple(limitations),
            sha256=recorded_sha,
        )


def fit_platt_calibrator(
    logits_or_scores: ArrayLike,
    y: ArrayLike,
) -> LogisticRegression:
    """Fit a 1D Platt scaling calibrator using L2-regularized ``LogisticRegression``.

    Why: fits strictly on a held-out calibration split so probabilities reflect empirical
    positive rates before abstention thresholds are selected.
    """
    scores = _as_finite_1d(logits_or_scores, "logits_or_scores")
    labels = _as_binary_labels(y, "y")
    if scores.shape[0] != labels.shape[0]:
        raise ValueError("logits_or_scores and y must have the same length.")
    if np.unique(labels).size < 2:
        raise ValueError("y must contain both classes (0 and 1) to fit a Platt calibrator.")

    calibrator = LogisticRegression(solver="lbfgs", max_iter=1000)
    calibrator.fit(scores.reshape(-1, 1), labels)
    return calibrator


def apply_platt_calibrator(
    calibrator: LogisticRegression,
    logits_or_scores: ArrayLike,
) -> NDArray[np.float64]:
    """Transform raw scores or logits into calibrated probabilities via a Platt calibrator."""
    scores = _as_finite_1d(logits_or_scores, "logits_or_scores")
    probs = np.asarray(calibrator.predict_proba(scores.reshape(-1, 1))[:, 1], dtype=np.float64)
    return np.clip(probs, 0.0, 1.0)


def fit_temperature(
    logits: ArrayLike,
    y: ArrayLike,
    *,
    bounds: tuple[float, float] = (1e-3, 100.0),
) -> float:
    """Fit scalar temperature ``T > 0`` minimizing binary negative log-likelihood on logits."""
    raw_logits = _as_finite_1d(logits, "logits")
    labels = _as_binary_labels(y, "y")
    if raw_logits.shape[0] != labels.shape[0]:
        raise ValueError("logits and y must have the same length.")
    if np.unique(labels).size < 2:
        raise ValueError("y must contain both classes (0 and 1) to fit temperature scaling.")
    low_bound, high_bound = bounds
    if not (0.0 < low_bound < high_bound and math.isfinite(high_bound)):
        raise ValueError(f"Invalid temperature bounds {bounds}; expected 0 < low < high.")

    labels_f = labels.astype(np.float64)

    def _nll(temperature: float) -> float:
        scaled = raw_logits / temperature
        # Numerically stable binary cross-entropy: log(1 + exp(z)) - y * z
        loss = np.logaddexp(0.0, scaled) - labels_f * scaled
        return float(np.mean(loss))

    result: Any = minimize_scalar(_nll, bounds=(low_bound, high_bound), method="bounded")
    temperature = float(result.x)
    if not math.isfinite(temperature) or temperature <= 0.0:
        raise RuntimeError(
            f"Temperature optimization failed with non-positive value {temperature}."
        )
    return temperature


def apply_temperature(logits: ArrayLike, temperature: float) -> NDArray[np.float64]:
    """Convert raw logits to temperature-scaled probabilities ``sigmoid(logits / T)``."""
    if not math.isfinite(temperature) or temperature <= 0.0:
        raise ValueError(f"temperature must be finite and > 0; got {temperature}.")
    raw_logits = _as_finite_1d(logits, "logits")
    return _sigmoid(raw_logits / temperature)


def expected_calibration_error(
    y_true: ArrayLike,
    y_prob: ArrayLike,
    n_bins: int = 10,
) -> float:
    """Compute uniform-width Expected Calibration Error (ECE) in ``[0.0, 1.0]``."""
    if n_bins < 1:
        raise ValueError(f"n_bins must be >= 1; got {n_bins}.")
    labels = _as_binary_labels(y_true, "y_true")
    probs = _as_probabilities(y_prob, "y_prob")
    if labels.shape[0] != probs.shape[0]:
        raise ValueError("y_true and y_prob must have the same length.")

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = float(labels.shape[0])
    ece = 0.0
    for idx in range(n_bins):
        left, right = float(edges[idx]), float(edges[idx + 1])
        if idx == 0:
            mask = (probs >= left) & (probs <= right)
        else:
            mask = (probs > left) & (probs <= right)
        count = int(np.count_nonzero(mask))
        if count == 0:
            continue
        bin_acc = float(np.mean(labels[mask]))
        bin_conf = float(np.mean(probs[mask]))
        ece += (count / total) * abs(bin_acc - bin_conf)
    return float(min(max(ece, 0.0), 1.0))


def _macro_f1(y_true: NDArray[np.int64], y_pred: NDArray[np.int64]) -> float:
    """Compute binary macro-F1 via ``sklearn.metrics.f1_score`` with zero-division=0."""
    score: Any = f1_score(
        y_true,
        y_pred,
        labels=[0, 1],
        average="macro",
        zero_division=cast(Any, 0),
    )
    return float(score)


def compute_slice_metrics(
    y_true: ArrayLike,
    y_prob: ArrayLike,
    tau_low: float,
    tau_high: float,
    baseline_preds: ArrayLike | None = None,
) -> SliceMetrics:
    """Compute selective, full-population, calibration, and ceiling-aware baseline metrics.

    Items with ``y_prob >= tau_high`` are predicted positive (1); items with
    ``y_prob <= tau_low`` (and not positive) are predicted negative (0); items strictly
    between ``tau_low`` and ``tau_high`` abstain (``inconclusive``).
    """
    _validate_threshold_pair(tau_low, tau_high)
    labels = _as_binary_labels(y_true, "y_true")
    probs = _as_probabilities(y_prob, "y_prob")
    if labels.shape[0] != probs.shape[0]:
        raise ValueError("y_true and y_prob must have the same length.")

    baseline_arr: NDArray[np.int64] | None = None
    if baseline_preds is not None:
        baseline_arr = _as_binary_labels(baseline_preds, "baseline_preds")
        if baseline_arr.shape[0] != labels.shape[0]:
            raise ValueError("baseline_preds must have the same length as y_true.")

    n = int(labels.shape[0])
    pred_pos = probs >= tau_high
    pred_neg = (~pred_pos) & (probs <= tau_low)
    assessed_mask = pred_pos | pred_neg
    assessed = int(np.count_nonzero(assessed_mask))
    abstained = n - assessed
    coverage = float(assessed / n)

    if assessed > 0:
        y_assessed = labels[assessed_mask]
        p_assessed = pred_pos[assessed_mask].astype(np.int64)
        cm = confusion_matrix(y_assessed, p_assessed, labels=[0, 1])
        tn, fp, fn, tp = (int(cm[0, 0]), int(cm[0, 1]), int(cm[1, 0]), int(cm[1, 1]))
        macro_f1: float | None = _macro_f1(y_assessed, p_assessed)
    else:
        tn = fp = fn = tp = 0
        macro_f1 = None

    human_total = int(np.count_nonzero(labels == 0))
    human_assessed = tn + fp
    assessed_fpr: float | None = float(fp / human_assessed) if human_assessed > 0 else None
    all_item_fpr: float | None = float(fp / human_total) if human_total > 0 else None

    forced_preds = (probs >= 0.5).astype(np.int64)
    forced_macro_f1 = _macro_f1(labels, forced_preds)

    # SRS S.9.2 full-population diagnostic: abstentions encode as -1 (FN for their true class).
    full_preds = np.where(assessed_mask, pred_pos.astype(np.int64), -1)
    full_population_macro_f1 = _macro_f1(labels, full_preds)

    roc_auc: float | None = (
        float(cast(Any, roc_auc_score(labels, probs))) if np.unique(labels).size == 2 else None
    )
    brier = float(brier_score_loss(labels, probs))
    ece = expected_calibration_error(labels, probs, n_bins=10)

    baseline_macro_f1: float | None = None
    delta: float | None = None
    relative_error_reduction: float | None = None
    if baseline_arr is not None and assessed > 0 and macro_f1 is not None:
        baseline_macro_f1 = _macro_f1(labels[assessed_mask], baseline_arr[assessed_mask])
        delta = macro_f1 - baseline_macro_f1
        baseline_error = 1.0 - baseline_macro_f1
        if baseline_error > 0.0:
            relative_error_reduction = delta / baseline_error
        else:
            relative_error_reduction = None

    return {
        "n": n,
        "assessed": assessed,
        "abstained": abstained,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "human_assessed": human_assessed,
        "human_total": human_total,
        "tau_low": float(tau_low),
        "tau_high": float(tau_high),
        "macro_f1": macro_f1,
        "coverage": coverage,
        "assessed_fpr": assessed_fpr,
        "all_item_fpr": all_item_fpr,
        "forced_macro_f1": forced_macro_f1,
        "full_population_macro_f1": full_population_macro_f1,
        "roc_auc": roc_auc,
        "brier": brier,
        "ece": ece,
        "baseline_macro_f1": baseline_macro_f1,
        "delta": delta,
        "relative_error_reduction": relative_error_reduction,
    }


def _build_grid(start: float, stop: float, step: float) -> list[float]:
    steps = int(math.floor((stop - start) / step + 1e-9))
    points = [round(start + idx * step, 10) for idx in range(steps + 1)]
    clamped = [min(max(val, start), stop) for val in points]
    if not clamped or not math.isclose(clamped[0], start, abs_tol=1e-9):
        clamped.insert(0, start)
    if not math.isclose(clamped[-1], stop, abs_tol=1e-9):
        clamped.append(stop)
    return sorted(set(clamped))


def _fast_selective_stats(
    labels: NDArray[np.int64],
    probs: NDArray[np.float64],
    tau_low: float,
    tau_high: float,
    human_total: int,
) -> tuple[float, float | None, float | None, float | None]:
    """Compute (coverage, macro_f1, assessed_fpr, all_item_fpr) without heavy metric overhead."""
    pred_pos = probs >= tau_high
    pred_neg = (~pred_pos) & (probs <= tau_low)
    assessed_mask = pred_pos | pred_neg
    n = labels.shape[0]
    assessed = int(np.count_nonzero(assessed_mask))
    coverage = float(assessed / n)
    if assessed == 0:
        return coverage, None, None, None

    is_pos = labels == 1
    is_neg = ~is_pos
    tp = int(np.count_nonzero(pred_pos & is_pos))
    fp = int(np.count_nonzero(pred_pos & is_neg))
    tn = int(np.count_nonzero(pred_neg & is_neg))
    fn = int(np.count_nonzero(pred_neg & is_pos))

    denom_0 = 2 * tn + fp + fn
    denom_1 = 2 * tp + fp + fn
    f1_0 = (2.0 * tn / denom_0) if denom_0 > 0 else 0.0
    f1_1 = (2.0 * tp / denom_1) if denom_1 > 0 else 0.0
    macro_f1 = 0.5 * (f1_0 + f1_1)

    human_assessed = tn + fp
    assessed_fpr = float(fp / human_assessed) if human_assessed > 0 else None
    all_item_fpr = float(fp / human_total) if human_total > 0 else None
    return coverage, macro_f1, assessed_fpr, all_item_fpr


def select_abstention_thresholds(
    val_probs: ArrayLike,
    val_labels: ArrayLike,
    max_fpr: float = MAX_FPR,
    min_coverage: float = MIN_COVERAGE,
    step: float = 0.02,
) -> ThresholdSelectionResult:
    """Deterministic validation-only grid search over ``(tau_low, tau_high)``.

    Searches ``0.0 <= tau_low <= 0.5 <= tau_high <= 1.0`` maximizing ``(macro_f1, coverage)``
    subject to ``coverage >= min_coverage``, ``assessed_fpr <= max_fpr``, and
    ``all_item_fpr <= max_fpr``. Returns ``feasible=False`` with a minimum-FPR fallback
    if no grid point satisfies all constraints.
    """
    probs = _as_probabilities(val_probs, "val_probs")
    labels = _as_binary_labels(val_labels, "val_labels")
    if probs.shape[0] != labels.shape[0]:
        raise ValueError("val_probs and val_labels must have the same length.")
    if np.unique(labels).size < 2:
        raise ValueError("val_labels must contain both classes (0 and 1).")
    if not (0.0 <= max_fpr <= 1.0) or not math.isfinite(max_fpr):
        raise ValueError(f"max_fpr must lie in [0.0, 1.0]; got {max_fpr}.")
    if not (0.0 < min_coverage <= 1.0) or not math.isfinite(min_coverage):
        raise ValueError(f"min_coverage must lie in (0.0, 1.0]; got {min_coverage}.")
    if not (0.0 < step <= 0.5) or not math.isfinite(step):
        raise ValueError(f"step must lie in (0.0, 0.5]; got {step}.")

    human_total = int(np.count_nonzero(labels == 0))
    low_grid = _build_grid(0.0, 0.5, step)
    high_grid = _build_grid(0.5, 1.0, step)

    best_feasible: tuple[tuple[float, float, float, float, float, float], float, float] | None = (
        None
    )
    best_fallback: tuple[tuple[float, float, float, float, float], float, float] | None = None

    for tau_low in low_grid:
        for tau_high in high_grid:
            coverage, macro_f1, assessed_fpr, all_item_fpr = _fast_selective_stats(
                labels, probs, tau_low, tau_high, human_total
            )
            if macro_f1 is None or assessed_fpr is None or all_item_fpr is None:
                continue

            if coverage >= min_coverage:
                fallback_key = (
                    -assessed_fpr,
                    -all_item_fpr,
                    macro_f1,
                    coverage,
                    -(tau_high - tau_low),
                )
                if best_fallback is None or fallback_key > best_fallback[0]:
                    best_fallback = (fallback_key, tau_low, tau_high)

                if assessed_fpr <= max_fpr and all_item_fpr <= max_fpr:
                    feasible_key = (
                        macro_f1,
                        coverage,
                        -assessed_fpr,
                        -all_item_fpr,
                        -(tau_high - tau_low),
                        tau_low,
                    )
                    if best_feasible is None or feasible_key > best_feasible[0]:
                        best_feasible = (feasible_key, tau_low, tau_high)

    if best_feasible is not None:
        _, chosen_low, chosen_high = best_feasible
        metrics = compute_slice_metrics(labels, probs, chosen_low, chosen_high)
        return ThresholdSelectionResult(
            tau_low=chosen_low,
            tau_high=chosen_high,
            feasible=True,
            metrics=metrics,
            reason=(
                f"Selected feasible thresholds ({chosen_low:.2f}, {chosen_high:.2f}) satisfying "
                f"coverage >= {min_coverage:.2f} and assessed/all-item FPR <= {max_fpr:.2f}."
            ),
        )

    if best_fallback is not None:
        _, chosen_low, chosen_high = best_fallback
    else:
        chosen_low, chosen_high = 0.5, 0.5
    metrics = compute_slice_metrics(labels, probs, chosen_low, chosen_high)
    return ThresholdSelectionResult(
        tau_low=chosen_low,
        tau_high=chosen_high,
        feasible=False,
        metrics=metrics,
        reason=(
            f"No threshold pair satisfied coverage >= {min_coverage:.2f} and "
            f"FPR <= {max_fpr:.2f}; returning lowest-FPR coverage-compliant fallback "
            f"({chosen_low:.2f}, {chosen_high:.2f})."
        ),
    )
