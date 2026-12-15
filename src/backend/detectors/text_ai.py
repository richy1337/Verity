"""M7a AI-generated text signal detector scaffold (MIS M7).

Extracts explainable observed text statistics today and defines the typed
``TextAIDetector`` and domain applicability gate ($g(r)$) contracts that Issue #117
will populate with a calibrated, versioned classifier.

TODO(#117): load frozen calibrated text AI model + threshold profile from ``models/text_ai/``
and implement held-out domain applicability gate ``g(r)`` (opinion, satire, poetry abstention).
"""

from __future__ import annotations

import re
import statistics

from backend.schemas import Applicability, DetectorOutput, Signal

SCAFFOLD_TEXT_AI_VERSION = "scaffold-text-ai-uncalibrated"


def extract_observed_text_signals(text: str) -> list[Signal]:
    """Measure simple, explainable text statistics: word variety and sentence-length variation.

    Why: gives the user real observed evidence even before a trained detector exists (FR3).
    """
    loc = f"chars 0-{len(text)}"
    words = re.findall(r"\w+", text.casefold())
    if not words:
        return []
    lengths = [len(re.findall(r"\w+", sentence)) for sentence in re.split(r"[.!?]+", text)]
    lengths = [length for length in lengths if length > 0]
    signals = [
        Signal(
            signal_id="text.vocabulary_diversity",
            source="observed_signal",
            locator=loc,
            summary=f"{len(set(words)) / len(words):.2f} of words are distinct.",
        )
    ]
    # Burstiness needs at least two sentences to compare.
    if len(lengths) >= 2:
        cv = statistics.pstdev(lengths) / statistics.fmean(lengths)
        signals.append(
            Signal(
                signal_id="text.burstiness",
                source="observed_signal",
                locator=loc,
                summary=f"Sentence length varies by {cv:.2f} (coefficient of variation).",
            )
        )
    return signals


def assess_domain_applicability(text: str) -> Applicability:
    """Stub for the SRS FR4 / MIS M7 domain applicability gate ``g(r)``.

    Returns ``"uncertain"`` until a verified held-out genre gate distinguishes supported
    informative prose from out-of-domain opinion, satire, or poetry so M9 fails closed
    to ``inconclusive`` (INV2, SR1).

    TODO(#117): replace stub with frozen, version-matched genre/domain gate verified on
    ``FX-ABST`` out-of-domain fixtures (opinion, satire, poetry).
    """
    _ = text
    return "uncertain"


class TextAIDetector:
    """Typed M7a detector interface for AI-generated text signals.

    TODO(#117): load immutable model weights and tokenizer in ``initialize()`` rather than
    per request (MIS Section 2), emit calibrated ``inference`` signals alongside observed
    statistics, and enforce ``MAX_FPR`` / ``MIN_COVERAGE`` via frozen ``ThresholdProfile``.
    """

    def __init__(self, model_version: str = SCAFFOLD_TEXT_AI_VERSION) -> None:
        self._model_version = model_version
        self._ready = False

    @property
    def ready(self) -> bool:
        """Whether immutable model artifacts have been initialized."""
        return self._ready

    @property
    def model_version(self) -> str:
        """Version identifier for the active text AI detector profile."""
        return self._model_version

    def initialize(self, model_dir: str | None = None) -> None:
        """Prepare immutable text-detector resources before serving requests.

        TODO(#117): load frozen weights and verify SHA-256 against ``models/text_ai/``.
        """
        _ = model_dir
        self._ready = True

    def extract_text(self, text: str) -> DetectorOutput:
        """Extract observed text signals and applicability status for M9 assessment.

        Returns ``available=False`` and ``calibrated_score=None`` until #117 activates a
        validated calibrated model, ensuring M9 never produces a directional verdict yet.
        """
        observed = extract_observed_text_signals(text)
        applicability = assess_domain_applicability(text)
        return DetectorOutput(
            track="ai_text",
            model_version=self._model_version,
            signals=observed,
            calibrated_score=None,
            applicability=applicability,
            available=False,
        )
