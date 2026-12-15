"""Local FastAPI analysis service for Verity (M5/M9 entry point).

No validated ML detector is active yet, so the service collects observed signals
and delegates to the fail-safe M9 ``AssessmentPolicy`` returning ``inconclusive``
without a directional verdict (INV2).

Run locally: ``uv run uvicorn backend.main:app --port 8000``
"""

import asyncio
import base64
import binascii
import json
import sys
from asyncio import create_subprocess_exec
from contextlib import suppress
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from backend.constants import (
    MAX_CONCURRENT_REQS,
    MAX_IMAGE_SIZE,
    MAX_RESPONSE_TIME,
)
from backend.detectors.fraud import FraudDetector
from backend.detectors.image_provenance import extract_image_provenance
from backend.detectors.text_ai import TextAIDetector, extract_observed_text_signals
from backend.policy import assess
from backend.schemas import (
    VERIFY_STEP,
    AnalyzeRequest,
    AnalyzeResponse,
    DetectorOutput,
    Signal,
    TrackAssessment,
)
from backend.validation import Rejection, validate_hostname, validate_image, validate_text

# Base64 turns every 3 bytes into 4 characters, so this is the longest valid encoding.
MAX_IMAGE_B64_LENGTH = 4 * -(-MAX_IMAGE_SIZE // 3)
CORS_ORIGIN_REGEX = r"^(chrome-extension://[a-z]{32}|https?://(127\.0\.0\.1|localhost)(:\d+)?)$"

_CHECK_RESULT = TypeAdapter(list[DetectorOutput] | Rejection)
_WORKER_SLOTS = asyncio.Semaphore(MAX_CONCURRENT_REQS)
_TEXT_AI_DETECTOR = TextAIDetector()
_FRAUD_DETECTOR = FraudDetector()

app = FastAPI(title="Verity analysis service")
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Verity-Session"],
)


@app.exception_handler(RequestValidationError)
async def _malformed(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Reply to a malformed request with the bad field names only.

    Why: FastAPI's default reply echoes the submitted input back, which could leak content (FR9).
    """
    fields = sorted({str(e["loc"][-1]) for e in exc.errors()})
    return JSONResponse({"error": {"code": "malformed_request", "fields": fields}}, status_code=422)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Report that the service is up.

    Why: availability probes and the extension connection badge rely on it (NFR8).
    """
    return {"status": "ok"}


@app.post("/api/v1/analyze", response_model=AnalyzeResponse)
async def analyze(req: AnalyzeRequest):
    """Validate one selection, then return its signals; invalid input gets a 422 rejection.

    Why: this is the single entry point the extension and demo walkthrough call (UC1, UC3).
    """
    try:
        result = await _check_in_worker(req)
    except TimeoutError:
        return _failed(
            req.req_id,
            "The check took too long. No assessment was made.",
            session_id=req.session_id,
        )
    except Exception:
        return _failed(
            req.req_id,
            "The analysis could not be completed.",
            session_id=req.session_id,
        )
    # Invalid input is refused before analysis and never enters the lifecycle (FR2, INV1).
    if isinstance(result, Rejection):
        return JSONResponse(
            {"error": {"code": result.code, "message": result.message}}, status_code=422
        )
    return assess(req.req_id, req.modality, result, session_id=req.session_id)


async def _check_in_worker(req: AnalyzeRequest) -> list[DetectorOutput] | Rejection:
    """Run one check in an isolated child process that can be killed at the deadline.

    Why: Python threads cannot be force-killed on timeout, so a stalled decode or model
    could outlive MAX_RESPONSE_TIME and hold user bytes in server memory (FR6, FR9, SR8).
    A short-lived subprocess guarantees hard termination and OS-level memory reclamation.
    TODO(#114): route admission, HTTP 503 burst refusal at MAX_CONCURRENT_REQS, and
    warm recyclable workers through M5 RequestCoordinator + M6 EphemeralStore.
    """
    async with asyncio.timeout(MAX_RESPONSE_TIME), _WORKER_SLOTS:
        # Serialize with ASCII escapes over a private pipe (not CLI args or temp files)
        # so lone UTF-16 surrogates reach validate_text intact and nothing touches disk.
        request = json.dumps(req.model_dump(mode="json")).encode("ascii")
        worker = await create_subprocess_exec(
            sys.executable,
            "-m",
            "backend.main",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            output, _ = await worker.communicate(request)
        finally:
            if worker.returncode is None:
                # A cancelled wait leaves the worker running. Stop it before returning a result.
                with suppress(ProcessLookupError):
                    worker.kill()
                await worker.wait()

    if worker.returncode != 0:
        raise RuntimeError("The analysis worker exited unexpectedly.")
    return _CHECK_RESULT.validate_json(output)


def _check(req: AnalyzeRequest) -> list[DetectorOutput] | Rejection:
    """Validate the payload and, if it passes, collect track detector outputs.

    Why: a single isolated worker owns validation and signal extraction for this selection.
    """
    if req.modality == "text":
        text_rejection = validate_text(req.payload)
        if text_rejection is not None:
            return text_rejection
        if req.page_hostname is not None:
            hostname_rejection = validate_hostname(req.page_hostname)
            if hostname_rejection is not None:
                return hostname_rejection
        return [
            _TEXT_AI_DETECTOR.extract_text(req.payload),
            _FRAUD_DETECTOR.extract_fraud(req.payload, req.page_hostname),
        ]

    # Images arrive as base64; accept an optional "data:image/...;base64," prefix.
    encoded = req.payload.split(",")[-1]
    # Refuse oversized payloads before decoding, so a huge upload costs no memory (H7).
    if len(encoded) > MAX_IMAGE_B64_LENGTH:
        return Rejection("image_too_large", "Images must be 10.0 MB or smaller.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return Rejection("corrupt_image", "The image could not be read.")
    info = validate_image(data)
    if isinstance(info, Rejection):
        return info
    return [
        extract_image_provenance(
            data,
            info,
            consent_external_synthid=req.consent_external_synthid,
        )
    ]


def _text_signals(text: str) -> list[Signal]:
    """Backwards-compatible alias delegating to M7a ``extract_observed_text_signals``."""
    return extract_observed_text_signals(text)


def _failed(req_id: UUID, message: str, session_id: UUID | None = None) -> AnalyzeResponse:
    """Build a ``failed`` response with no signals.

    Why: a timeout or crash must show as failed, never as a safe result (FR6, SR4, H6).
    """
    return AnalyzeResponse(
        req_id=req_id,
        session_id=session_id,
        status="failed",
        summary_label="The check could not be completed",
        uncertainty=message,
    )


__all__ = [
    "AnalyzeRequest",
    "AnalyzeResponse",
    "CORS_ORIGIN_REGEX",
    "MAX_IMAGE_B64_LENGTH",
    "Signal",
    "TrackAssessment",
    "VERIFY_STEP",
    "app",
]


if __name__ == "__main__":
    # A worker handles one selection, then exits and releases its input.
    # Keep JSON escapes intact so the validator can reject text that cannot be encoded as UTF-8.
    request = AnalyzeRequest.model_validate(json.load(sys.stdin.buffer))
    sys.stdout.buffer.write(_CHECK_RESULT.dump_json(_check(request)))
