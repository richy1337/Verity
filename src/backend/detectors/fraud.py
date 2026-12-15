"""M7b fraud and scam risk detector scaffold (Fraud Option A, MIS M7).

Accepts ONLY user-selected text and an optional validated bare ``page_hostname``
(never full URLs, paths, query strings, fragments, or cookies) to preserve FR9
ephemeral privacy boundaries while preparing for calibrated phishing/scam signals.

TODO(#118): implement Fraud Option A feature extraction (embedded URL cues, urgency /
credential-harvesting / impersonation cues, optional hostname heuristics) and load the
calibrated fraud classifier + threshold profile from ``models/fraud/``.
"""

from __future__ import annotations

from backend.schemas import DetectorOutput

SCAFFOLD_FRAUD_VERSION = "scaffold-fraud-option-a-uncalibrated"


class FraudDetector:
    """Typed M7b detector interface for Fraud Option A (text + optional bare hostname).

    Why: keeps scam/phishing risk assessment on a dedicated ``fraud_risk`` track separate
    from AI-text detection while guaranteeing FR5 (never proves fraud) and SR2
    (non-accusatory framing).

    TODO(#118): load frozen calibrated fraud model in ``initialize()`` and emit grounded
    ``observed_signal`` / ``inference`` evidence with calibrated scores.
    """

    def __init__(self, model_version: str = SCAFFOLD_FRAUD_VERSION) -> None:
        self._model_version = model_version
        self._ready = False

    @property
    def ready(self) -> bool:
        """Whether immutable fraud-detector artifacts have been initialized."""
        return self._ready

    @property
    def model_version(self) -> str:
        """Version identifier for the active fraud detector profile."""
        return self._model_version

    def initialize(self, model_dir: str | None = None) -> None:
        """Prepare immutable fraud-detector resources before serving requests.

        TODO(#118): load frozen weights and verify SHA-256 against ``models/fraud/``.
        """
        _ = model_dir
        self._ready = True

    def extract_fraud(
        self,
        text: str,
        page_hostname: str | None = None,
    ) -> DetectorOutput:
        """Analyze selected text and optional bare hostname for scam/phishing signals.

        Returns ``available=False`` and ``calibrated_score=None`` until #118 activates a
        validated model so M9 safely abstains (``inconclusive``) with no false accusations.
        """
        _ = text, page_hostname
        return DetectorOutput(
            track="fraud_risk",
            model_version=self._model_version,
            signals=[],
            calibrated_score=None,
            applicability="uncertain",
            available=False,
        )
