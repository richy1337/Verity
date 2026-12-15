"""M8 image provenance and optional SynthID watermark scaffold (MIS M8, FR8, FR13).

Statistical AI-image classification has been formally retired after Fall pilot and
PR #104 evaluations showed clean authentic FPRs (23.8%--55.2%) far above the 10%
``MAX_FPR`` safety ceiling. M8 is scoped exclusively to local in-memory C2PA Content
Credentials and EXIF provenance inspection plus an optional, explicitly FR8-consented
external SynthID watermark check.

TODO(#115): wire local in-memory ``c2pa-python`` Content Credentials verification.
TODO(#116): wire optional FR8-consented Vertex AI Verify AI SynthID adapter (must make
zero outbound network calls whenever ``consent_external_synthid`` is ``False``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from backend.schemas import DetectorOutput, ProvenanceStatus, Signal
from backend.validation import ImageInfo

SCAFFOLD_IMAGE_PROVENANCE_VERSION: Final[str] = "scaffold-image-provenance-exif-only"

IMAGE_PROVENANCE_DISCLOSURE: Final[str] = (
    "Statistical AI-image classification is disabled because pixel-level classifiers "
    "exceed Verity's false-positive safety limit on authentic photos. Image checks inspect "
    "local C2PA Content Credentials and EXIF camera metadata, plus an optional external "
    "SynthID watermark check only when you explicitly consent per request. Missing metadata "
    "is common after re-encoding or social uploads and does not prove AI generation or "
    "manipulation."
)

SynthIDCheckStatus = Literal["not_requested", "unavailable", "detected", "not_detected"]


@dataclass(frozen=True)
class ProvenanceObservation:
    """Separate EXIF, C2PA, and optional SynthID observations matching MIS Table 1.

    Why: keeps cryptographic provenance (C2PA/SynthID) distinct from forgeable EXIF
    metadata and ensures absence is never reported as proof of deliberate stripping.
    """

    exif_status: ProvenanceStatus
    c2pa_status: ProvenanceStatus
    synthid_status: SynthIDCheckStatus = "not_requested"
    exif_check_performed: str = "Pillow EXIF header inspection"
    c2pa_check_performed: str = "C2PA parser not yet enabled (TODO #115)"
    synthid_check_performed: str = "Not requested (FR8 consent not granted)"


def extract_image_provenance(
    data: bytes,
    info: ImageInfo,
    consent_external_synthid: bool = False,
) -> DetectorOutput:
    """Inspect validated static image bytes for local provenance signals and SynthID gate.

    Preserves the existing ``image.container`` and ``image.exif`` observed signals and
    guarantees zero outbound network calls whenever ``consent_external_synthid`` is
    ``False`` (FR8). Missing metadata is reported strictly as missing provenance, never
    as evidence of generation or manipulation (MIS M8, FR13).

    TODO(#115): parse in-memory C2PA manifests via ``c2pa-python`` without writing to disk.
    TODO(#116): invoke Vertex AI Verify AI SynthID adapter ONLY when
    ``consent_external_synthid`` is ``True`` and retention parity holds.
    """
    _ = data  # Reserved for in-memory C2PA parsing (#115) and consented SynthID (#116).

    exif_status: ProvenanceStatus = (
        "present_valid" if info.exif_fields > 0 else "absent_or_stripped"
    )
    # C2PA parsing is pending #115; absence of a verified manifest never implies tampering.
    c2pa_status: ProvenanceStatus = "absent_or_stripped"

    if consent_external_synthid:
        # TODO(#116): call Vertex AI Verify AI SynthID adapter after retention-parity check.
        synthid_status: SynthIDCheckStatus = "unavailable"
    else:
        # Strict FR8 gate: zero outbound network calls when consent is False.
        synthid_status = "not_requested"

    _ = ProvenanceObservation(
        exif_status=exif_status,
        c2pa_status=c2pa_status,
        synthid_status=synthid_status,
    )

    signals = [
        Signal(
            signal_id="image.container",
            source="observed_signal",
            locator="file header",
            summary=f"{info.format} image, {info.width}x{info.height} px.",
        ),
        Signal(
            signal_id="image.exif",
            source="observed_signal",
            locator="EXIF block",
            # Missing metadata is reported as missing provenance, not as manipulation.
            summary=(
                f"{info.exif_fields} camera metadata fields"
                if info.exif_fields
                else "No camera metadata (common after uploads; not evidence of generation)."
            ),
        ),
    ]

    return DetectorOutput(
        track="image_provenance",
        model_version=SCAFFOLD_IMAGE_PROVENANCE_VERSION,
        signals=signals,
        calibrated_score=None,
        applicability="supported",
        available=False,
        provenance_status=c2pa_status if exif_status == "absent_or_stripped" else exif_status,
        disclosure=IMAGE_PROVENANCE_DISCLOSURE,
        limitations=[
            (
                "EXIF camera metadata can be stripped during upload or edited and "
                "does not prove authenticity."
            ),
        ],
    )


class ImageProvenanceDetector:
    """Typed M8 detector wrapper matching the MIS abstract-object lifecycle."""

    def __init__(self, model_version: str = SCAFFOLD_IMAGE_PROVENANCE_VERSION) -> None:
        self._model_version = model_version
        self._ready = False

    @property
    def ready(self) -> bool:
        """Whether provenance parser resources have been initialized."""
        return self._ready

    def initialize(self) -> None:
        """Initialize local provenance parser resources (no network I/O).

        TODO(#115): verify ``c2pa-python`` trust-list configuration in memory.
        """
        self._ready = True

    def extract_image(
        self,
        data: bytes,
        info: ImageInfo,
        consent_external_synthid: bool = False,
    ) -> DetectorOutput:
        """Run local provenance inspection and optional FR8-consented SynthID check."""
        return extract_image_provenance(
            data,
            info,
            consent_external_synthid=consent_external_synthid,
        )


__all__ = [
    "IMAGE_PROVENANCE_DISCLOSURE",
    "ImageProvenanceDetector",
    "ProvenanceObservation",
    "ProvenanceStatus",
    "SCAFFOLD_IMAGE_PROVENANCE_VERSION",
    "SynthIDCheckStatus",
    "extract_image_provenance",
]
