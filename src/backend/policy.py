"""M9 assessment policy and abstention decision scaffold (MIS M9).

Combines M7/M8 ``DetectorOutput`` records into multi-track ``TrackAssessment`` entries
and a top-level ``AnalyzeResponse``. Until Issue #119 wires frozen calibrated threshold
profiles (``tau_low``, ``tau_high``), signal agreement checks, and domain gate
enforcement, this policy fails safely closed to ``inconclusive`` with
``LIMIT_NO_GUARANTEE`` and image provenance disclosure (FR3--FR5, INV2, SR1--SR3).

TODO(#119): load frozen validation-derived ``ThresholdProfile`` artifacts, enforce the
MIS M9 decision predicate ``b and (p <= tau_low or p >= tau_high)``, detect cross-signal
conflict, and require a plain-language ``false_positive_warning`` whenever
``direction == "higher"`` (FR3(d)).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from backend.constants import LIMIT_NO_GUARANTEE
from backend.schemas import (
    VERIFY_STEP,
    AnalyzeResponse,
    DetectorOutput,
    Modality,
    Signal,
    TrackAssessment,
)

DEFAULT_INCONCLUSIVE_LABEL = "Not enough reliable evidence to assess this selection"
DEFAULT_INCONCLUSIVE_UNCERTAINTY = "No validated detector is active yet, so no direction is given."


@dataclass(frozen=True)
class PolicyProfile:
    """Immutable M9 calibration and decision profile identifiers (MIS Table 1 Config)."""

    profile_id: str = "scaffold-fail-safe"
    ai_text_model_version: str = "scaffold-text-ai-uncalibrated"
    fraud_model_version: str = "scaffold-fraud-option-a-uncalibrated"
    image_provenance_version: str = "scaffold-image-provenance-exif-only"
    abstention_margin: float = 0.5


def _dedupe_preserving_order(items: Sequence[str]) -> list[str]:
    """Return unique non-empty strings while preserving first-seen order."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


class AssessmentPolicy:
    """Typed M9 assessment policy producing fail-safe ``AnalyzeResponse`` objects.

    TODO(#119): validate loaded ``ThresholdProfile`` SHA-256 digests in ``initialize()``
    and enable directional ``completed`` decisions only when applicability is supported,
    observed evidence is grounded, signals agree, and ``calibrated_score`` clears the
    calibrated abstention band.
    """

    def __init__(self, profile: PolicyProfile | None = None) -> None:
        self._profile = profile or PolicyProfile()
        self._ready = False

    @property
    def ready(self) -> bool:
        """Whether the policy profile has been initialized."""
        return self._ready

    @property
    def profile(self) -> PolicyProfile:
        """Active immutable policy profile."""
        return self._profile

    def initialize(self, profile: PolicyProfile | None = None) -> None:
        """Bind an immutable policy profile before serving requests.

        TODO(#119): load and verify frozen ``thresholds.json`` profiles from ``models/``.
        """
        if profile is not None:
            self._profile = profile
        self._ready = True

    def assess_track(self, output: DetectorOutput) -> TrackAssessment:
        """Convert one ``DetectorOutput`` into a fail-safe ``TrackAssessment``.

        Missing, uncalibrated, or out-of-domain tracks always abstain cleanly as
        ``inconclusive`` with ``direction="none"`` and ``LIMIT_NO_GUARANTEE`` (INV2, SR1).
        """
        limitations = _dedupe_preserving_order([LIMIT_NO_GUARANTEE, *output.limitations])
        verification_steps = _dedupe_preserving_order([VERIFY_STEP, *output.verification_steps])

        # TODO(#119): evaluate calibrated thresholds (tau_low / tau_high), applicability,
        # grounded-signal support, conflict checks, and mandatory FR3(d) false-positive
        # warnings once validated models are enabled.
        return TrackAssessment(
            track=output.track,
            status="inconclusive",
            direction="none",
            summary_label=DEFAULT_INCONCLUSIVE_LABEL,
            calibrated_score=None,
            uncertainty=DEFAULT_INCONCLUSIVE_UNCERTAINTY,
            false_positive_warning=None,
            signals=list(output.signals),
            limitations=limitations,
            verification_steps=verification_steps,
        )

    def assess(
        self,
        req_id: UUID,
        modality: Modality,
        outputs: Sequence[DetectorOutput],
        session_id: UUID | None = None,
    ) -> AnalyzeResponse:
        """Assemble the multi-track ``AnalyzeResponse`` from M7/M8 detector outputs."""
        _ = modality
        tracks = [self.assess_track(output) for output in outputs]
        signals: list[Signal] = [signal for output in outputs for signal in output.signals]

        extra_limitations = [item for output in outputs for item in output.limitations]
        limitations = _dedupe_preserving_order([LIMIT_NO_GUARANTEE, *extra_limitations])

        extra_steps = [step for output in outputs for step in output.verification_steps]
        verification_steps = _dedupe_preserving_order([VERIFY_STEP, *extra_steps])

        disclosure = next(
            (output.disclosure for output in outputs if output.disclosure is not None),
            None,
        )

        return AnalyzeResponse(
            req_id=req_id,
            session_id=session_id,
            status="inconclusive",
            summary_label=DEFAULT_INCONCLUSIVE_LABEL,
            uncertainty=DEFAULT_INCONCLUSIVE_UNCERTAINTY,
            tracks=tracks,
            signals=signals,
            limitations=limitations,
            verification_steps=verification_steps,
            disclosure=disclosure,
        )


_DEFAULT_POLICY = AssessmentPolicy()


def assess(
    req_id: UUID,
    modality: Modality,
    outputs: Sequence[DetectorOutput],
    session_id: UUID | None = None,
) -> AnalyzeResponse:
    """Assess detector outputs using the default fail-safe M9 ``AssessmentPolicy``."""
    return _DEFAULT_POLICY.assess(req_id, modality, outputs, session_id=session_id)
