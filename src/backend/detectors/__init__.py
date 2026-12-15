"""M7/M8 signal detector package for Verity (text AI, fraud risk, image provenance)."""

from backend.detectors.fraud import SCAFFOLD_FRAUD_VERSION, FraudDetector
from backend.detectors.image_provenance import (
    IMAGE_PROVENANCE_DISCLOSURE,
    SCAFFOLD_IMAGE_PROVENANCE_VERSION,
    ImageProvenanceDetector,
    ProvenanceObservation,
    ProvenanceStatus,
    SynthIDCheckStatus,
    extract_image_provenance,
)
from backend.detectors.text_ai import (
    SCAFFOLD_TEXT_AI_VERSION,
    TextAIDetector,
    assess_domain_applicability,
    extract_observed_text_signals,
)
from backend.schemas import Applicability, DetectorOutput

__all__ = [
    "Applicability",
    "DetectorOutput",
    "FraudDetector",
    "IMAGE_PROVENANCE_DISCLOSURE",
    "ImageProvenanceDetector",
    "ProvenanceObservation",
    "ProvenanceStatus",
    "SCAFFOLD_FRAUD_VERSION",
    "SCAFFOLD_IMAGE_PROVENANCE_VERSION",
    "SCAFFOLD_TEXT_AI_VERSION",
    "SynthIDCheckStatus",
    "TextAIDetector",
    "assess_domain_applicability",
    "extract_image_provenance",
    "extract_observed_text_signals",
]
