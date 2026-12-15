"""Canonical Pydantic v2 API contracts and internal detector records for Verity.

Shared between the FastAPI analysis service (M5/M9) and the Chrome MV3 extension
(M1--M3, ``src/extension/src/types.ts``). Every displayed claim carries an explicit
evidence source tag (FR7, SR5, H3), and every assessment carries ``LIMIT_NO_GUARANTEE``
(FR5, SR3).
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.constants import LIMIT_NO_GUARANTEE

VERIFY_STEP = "Check the original source or ask its author before relying on this content."

Modality = Literal["text", "image"]
EvidenceSource = Literal["observed_signal", "external_reference", "inference"]
TrackName = Literal["ai_text", "fraud_risk", "image_provenance"]
TrackStatus = Literal["completed", "inconclusive"]
Direction = Literal["higher", "lower", "none"]
RequestStatus = Literal["pending", "completed", "inconclusive", "failed", "cancelled"]
Applicability = Literal["supported", "unsupported", "uncertain"]
ProvenanceStatus = Literal["present_valid", "absent_or_stripped", "inconsistent"]


class AnalyzeRequest(BaseModel):
    """Client submission to ``POST /api/v1/analyze``.

    Extra fields (such as legacy ``session_token``) are accepted and ignored so
    existing PoC clients stay compatible while typed fields guard service admission.
    ``page_hostname`` follows Fraud Option A (optional bare hostname only; never a
    full URL, path, query string, or cookie). ``consent_external_synthid`` defaults
    to ``False`` to enforce explicit per-request opt-in for external SynthID checks
    (FR8).
    """

    req_id: UUID
    session_id: UUID | None = None
    modality: Modality
    payload: str  # text selection, or base64-encoded static image bytes
    page_hostname: str | None = None
    consent_external_synthid: bool = False


class Signal(BaseModel):
    """One piece of evidence: where it came from, where it is, and what it says.

    Why: every displayed claim must be tagged with its source (FR7, SR5, H3).
    """

    signal_id: str
    source: EvidenceSource
    locator: str
    summary: str


class TrackAssessment(BaseModel):
    """Per-track assessment record (``ai_text``, ``fraud_risk``, or ``image_provenance``).

    Why: multi-track results keep AI-text, fraud-risk, and image-provenance evidence
    separate so a missing or inconclusive track never implies safety on another (INV2).
    """

    track: TrackName
    status: TrackStatus
    direction: Direction = "none"
    summary_label: str
    calibrated_score: float | None = None
    uncertainty: str
    false_positive_warning: str | None = None
    signals: list[Signal] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=lambda: [LIMIT_NO_GUARANTEE])
    verification_steps: list[str] = Field(default_factory=list)


class AnalyzeResponse(BaseModel):
    """Service response matching SRS S.5 and the Chrome extension result card (M3).

    Why: pairs request identity and 5-state lifecycle status with visible uncertainty,
    tagged evidence, plain-language limitations, verification steps, and optional
    track-level disclosures so the UI never displays a bare score (FR3--FR7, SR1--SR4).
    """

    req_id: UUID
    session_id: UUID | None = None
    status: RequestStatus
    summary_label: str
    uncertainty: str
    tracks: list[TrackAssessment] = Field(default_factory=list)
    signals: list[Signal] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=lambda: [LIMIT_NO_GUARANTEE])
    verification_steps: list[str] = Field(default_factory=lambda: [VERIFY_STEP])
    disclosure: str | None = None


class DetectorOutput(BaseModel):
    """Internal M7/M8 detector output consumed by the M9 assessment policy.

    Why: decouples signal extraction from abstention calibration and threshold policy
    so detectors remain stateless and swappable without changing the API envelope.
    """

    model_config = ConfigDict(frozen=True)

    track: TrackName
    model_version: str
    signals: list[Signal] = Field(default_factory=list)
    calibrated_score: float | None = None
    applicability: Applicability = "uncertain"
    available: bool = False
    provenance_status: ProvenanceStatus | None = None
    disclosure: str | None = None
    limitations: list[str] = Field(default_factory=list)
    verification_steps: list[str] = Field(default_factory=list)
