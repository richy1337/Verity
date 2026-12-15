"""Unit tests for Wave 1 Rev 0 backend contracts, validation, CORS, and module scaffolds."""

from __future__ import annotations

import base64
import itertools
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import main as backend_main
from backend import schemas
from backend.constants import (
    LIMIT_NO_GUARANTEE,
    MAX_CONCURRENT_REQS,
    MAX_DELIVERY_RECORD_AGE,
    MAX_RETENTION_TIME,
)
from backend.coordinator import (
    CoordinatorConfig,
    CoordinatorReason,
    LifecycleGuard,
    RequestCoordinator,
    WorkEvent,
    evaluate_lifecycle,
)
from backend.detectors import (
    IMAGE_PROVENANCE_DISCLOSURE,
    FraudDetector,
    ImageProvenanceDetector,
    TextAIDetector,
    assess_domain_applicability,
    extract_image_provenance,
    extract_observed_text_signals,
)
from backend.ephemeral import (
    CheckKey,
    CleanupReceipt,
    EphemeralReason,
    InMemoryEphemeralStore,
    WorkerLease,
)
from backend.policy import AssessmentPolicy, PolicyProfile, assess
from backend.schemas import (
    VERIFY_STEP,
    AnalyzeRequest,
    AnalyzeResponse,
    DetectorOutput,
    Signal,
    TrackAssessment,
)
from backend.validation import ImageInfo, Rejection, validate_hostname
from conftest import SAMPLE_TEXT, make_image

client = TestClient(backend_main.app)


def test_main_reexports_shared_schema_types() -> None:
    """Imports from ``backend.main`` resolve to the canonical ``backend.schemas`` models."""
    assert backend_main.AnalyzeRequest is schemas.AnalyzeRequest
    assert backend_main.AnalyzeResponse is schemas.AnalyzeResponse
    assert backend_main.Signal is schemas.Signal
    assert backend_main.TrackAssessment is schemas.TrackAssessment


def test_analyze_request_defaults_and_extra_fields() -> None:
    """``AnalyzeRequest`` enforces defaults (FR8 off, optional hostname) and ignores extras."""
    req_id = uuid.uuid4()
    req = AnalyzeRequest.model_validate(
        {
            "req_id": str(req_id),
            "modality": "text",
            "payload": SAMPLE_TEXT,
            "session_token": "legacy-ignored-field",
        }
    )
    assert req.req_id == req_id
    assert req.session_id is None
    assert req.page_hostname is None
    assert req.consent_external_synthid is False


def test_schema_default_factories_do_not_share_mutable_lists() -> None:
    """Mutating list fields on one model instance never leaks into another instance."""
    t1 = TrackAssessment(
        track="ai_text",
        status="inconclusive",
        summary_label="Uncertain",
        uncertainty="No model.",
    )
    t2 = TrackAssessment(
        track="fraud_risk",
        status="inconclusive",
        summary_label="Uncertain",
        uncertainty="No model.",
    )
    t1.limitations.append("extra")
    t1.verification_steps.append("step")
    assert t2.limitations == [LIMIT_NO_GUARANTEE]
    assert t2.verification_steps == []

    r1 = AnalyzeResponse(
        req_id=uuid.uuid4(),
        status="inconclusive",
        summary_label="Uncertain",
        uncertainty="No model.",
    )
    r2 = AnalyzeResponse(
        req_id=uuid.uuid4(),
        status="inconclusive",
        summary_label="Uncertain",
        uncertainty="No model.",
    )
    r1.limitations.append("extra")
    r1.verification_steps.append("step")
    assert r2.limitations == [LIMIT_NO_GUARANTEE]
    assert r2.verification_steps == [VERIFY_STEP]


def test_signal_rejects_unknown_source_tag() -> None:
    """Evidence source tags are strictly constrained to FR7/SR5 literals."""
    with pytest.raises(ValidationError):
        Signal(
            signal_id="bad.source",
            source="untrusted_guess",  # type: ignore[arg-type]
            locator="chars 0-10",
            summary="Should fail validation.",
        )


@pytest.mark.parametrize(
    "status",
    ["pending", "completed", "inconclusive", "failed", "cancelled"],
)
def test_analyze_response_accepts_five_lifecycle_statuses(status: str) -> None:
    """All five SRS lifecycle statuses validate cleanly in ``AnalyzeResponse``."""
    resp = AnalyzeResponse.model_validate(
        {
            "req_id": str(uuid.uuid4()),
            "status": status,
            "summary_label": "Status",
            "uncertainty": "Details",
        }
    )
    assert resp.status == status
    assert resp.disclosure is None


@pytest.mark.parametrize(
    "hostname",
    [
        "example.com",
        "Example.COM",
        "sub-1.example.co.uk",
        "localhost",
        "127.0.0.1",
        "münchen.de",
        "xn--mnchen-3ya.de",
        "a" * 63 + ".com",
        ".".join(["a" * 62] * 4) + ".x",  # 253 chars total: 62*4 + 3 + 2 = 253
    ],
)
def test_validate_hostname_accepts_bare_rfc1123_and_idna_hosts(hostname: str) -> None:
    """Valid bare RFC-1123 and IDNA hostnames pass M4 validation."""
    assert validate_hostname(hostname) is None


@pytest.mark.parametrize(
    "bad_hostname",
    [
        "",
        "   ",
        " example.com",
        "example.com ",
        "exa mple.com",
        "example.com\n",
        "https://example.com",
        "http://example.com/path",
        "example.com/login",
        "example.com\\path",
        "example.com?token=SECRET123",
        "example.com#frag",
        "user:pass@example.com",
        "user@example.com",
        "example.com:8080",
        ".example.com",
        "example.com.",
        "a..b.com",
        "-leading.com",
        "trailing-.com",
        "under_score.com",
        "example.com%2f",
        "bad\x00host.com",
        "a" * 64 + ".com",
        ".".join(["a" * 63] * 4) + ".ab",  # > 253 chars
    ],
)
def test_validate_hostname_rejects_urls_credentials_and_malformed_hosts(bad_hostname: str) -> None:
    """URLs, paths, queries, userinfo, whitespace, and oversized labels are rejected safely."""
    rejection = validate_hostname(bad_hostname)
    assert isinstance(rejection, Rejection)
    assert rejection.code == "invalid_hostname"
    assert "SECRET123" not in rejection.message
    assert "user:pass" not in rejection.message


@pytest.mark.parametrize(
    "origin",
    [
        "chrome-extension://" + "a" * 32,
        "http://127.0.0.1",
        "http://127.0.0.1:8000",
        "http://localhost:5173",
        "https://localhost",
    ],
)
def test_cors_preflight_allows_extension_and_localhost_origins(origin: str) -> None:
    """Chrome extension IDs and localhost origins receive CORS preflight approval."""
    res = client.options(
        "/api/v1/analyze",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-Verity-Session",
        },
    )
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == origin
    allowed_methods = res.headers.get("access-control-allow-methods", "")
    assert "POST" in allowed_methods
    allowed_headers = res.headers.get("access-control-allow-headers", "").lower()
    assert "x-verity-session" in allowed_headers
    assert "content-type" in allowed_headers


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example.com",
        "http://localhost.evil.com",
        "chrome-extension://short",
        "chrome-extension://" + "A" * 32,
        "chrome-extension://" + "a" * 33,
    ],
)
def test_cors_preflight_blocks_untrusted_origins(origin: str) -> None:
    """Arbitrary webpage origins and malformed extension IDs are not granted CORS access."""
    res = client.options(
        "/api/v1/analyze",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert "access-control-allow-origin" not in res.headers


def test_api_text_with_valid_hostname_returns_multi_track_inconclusive() -> None:
    """Text checks populate ``ai_text`` and ``fraud_risk`` tracks and echo ``session_id``."""
    req_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())
    res = client.post(
        "/api/v1/analyze",
        json={
            "req_id": req_id,
            "session_id": session_id,
            "modality": "text",
            "payload": SAMPLE_TEXT,
            "page_hostname": "news.example.com",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["req_id"] == req_id
    assert data["session_id"] == session_id
    assert data["status"] == "inconclusive"
    assert data["disclosure"] is None
    assert [track["track"] for track in data["tracks"]] == ["ai_text", "fraud_risk"]
    assert all(track["status"] == "inconclusive" for track in data["tracks"])
    assert all(track["direction"] == "none" for track in data["tracks"])
    assert LIMIT_NO_GUARANTEE in data["limitations"]


def test_api_text_with_invalid_hostname_returns_422_without_echoing() -> None:
    """Passing a full URL in ``page_hostname`` fails validation with ``invalid_hostname``."""
    res = client.post(
        "/api/v1/analyze",
        json={
            "req_id": str(uuid.uuid4()),
            "modality": "text",
            "payload": SAMPLE_TEXT,
            "page_hostname": "https://evil.example.com/reset?token=TOP_SECRET_QUERY",
        },
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_hostname"
    assert "TOP_SECRET_QUERY" not in res.text


def test_api_image_includes_provenance_disclosure_and_track() -> None:
    """Image checks include the retired-classifier disclosure and ``image_provenance`` track."""
    payload = base64.b64encode(make_image("PNG")).decode("ascii")
    res = client.post(
        "/api/v1/analyze",
        json={
            "req_id": str(uuid.uuid4()),
            "modality": "image",
            "payload": payload,
            "consent_external_synthid": False,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "inconclusive"
    assert data["disclosure"] == IMAGE_PROVENANCE_DISCLOSURE
    assert [track["track"] for track in data["tracks"]] == ["image_provenance"]
    assert {s["signal_id"] for s in data["signals"]} == {"image.container", "image.exif"}


def test_detector_and_policy_scaffolds_fail_safe() -> None:
    """M7a, M7b, M8, and M9 scaffolds produce typed outputs and fail closed to inconclusive."""
    assert assess_domain_applicability(SAMPLE_TEXT) == "uncertain"
    observed = extract_observed_text_signals(SAMPLE_TEXT)
    assert len(observed) == 2

    text_detector = TextAIDetector()
    text_detector.initialize()
    assert text_detector.ready
    text_out = text_detector.extract_text(SAMPLE_TEXT)
    assert text_out.track == "ai_text"
    assert text_out.available is False
    assert text_out.calibrated_score is None
    assert text_out.signals == observed

    fraud_detector = FraudDetector()
    fraud_detector.initialize()
    assert fraud_detector.ready
    fraud_out = fraud_detector.extract_fraud(SAMPLE_TEXT, page_hostname="example.com")
    assert fraud_out.track == "fraud_risk"
    assert fraud_out.available is False
    assert fraud_out.calibrated_score is None

    img_bytes = make_image("JPEG")
    info_no_exif = ImageInfo("JPEG", 128, 96, 0)
    img_detector = ImageProvenanceDetector()
    img_detector.initialize()
    assert img_detector.ready
    img_out = img_detector.extract_image(img_bytes, info_no_exif, consent_external_synthid=False)
    assert img_out.track == "image_provenance"
    assert img_out.disclosure == IMAGE_PROVENANCE_DISCLOSURE
    assert img_out.provenance_status == "absent_or_stripped"
    assert "not evidence of generation" in img_out.signals[1].summary

    img_with_exif = extract_image_provenance(
        img_bytes, ImageInfo("JPEG", 128, 96, 4), consent_external_synthid=True
    )
    assert img_with_exif.provenance_status == "present_valid"
    assert "4 camera metadata fields" in img_with_exif.signals[1].summary

    policy = AssessmentPolicy()
    policy.initialize(PolicyProfile(profile_id="test-profile"))
    assert policy.ready
    assert policy.profile.profile_id == "test-profile"
    resp = assess(uuid.uuid4(), "image", [img_out])
    assert resp.status == "inconclusive"
    assert resp.disclosure == IMAGE_PROVENANCE_DISCLOSURE
    assert resp.limitations[0] == LIMIT_NO_GUARANTEE
    assert len(resp.tracks) == 1
    assert resp.tracks[0].direction == "none"


def test_evaluate_lifecycle_covers_all_32_guard_assignments() -> None:
    """SRS S.9.1 / MIS ``TblLifecycle`` 5-row partition holds across all 2^5 = 32 assignments."""
    for c, d, e, a, v in itertools.product((False, True), repeat=5):
        actual = evaluate_lifecycle(LifecycleGuard(c, d, e, a, v))
        if c:
            expected = "cancelled"
        elif d or e:
            expected = "failed"
        elif not a:
            expected = "pending"
        elif not v:
            expected = "inconclusive"
        else:
            expected = "completed"
        assert actual == expected


def test_ephemeral_store_lease_and_release_outcomes() -> None:
    """M6 enforces initialization, session+token lease checks, reference drop, and timing."""
    now = [100.0]
    store = InMemoryEphemeralStore(clock=lambda: now[0])
    key = CheckKey(session_id=uuid.uuid4(), req_id=uuid.uuid4())
    other_key = CheckKey(session_id=uuid.uuid4(), req_id=uuid.uuid4())

    before_init = store.hold(key, "secret-payload")
    assert isinstance(before_init, EphemeralReason) and before_init.code == "not_initialized"

    assert store.initialize(MAX_RETENTION_TIME) is None
    assert store.ready

    lease = store.hold(key, "secret-payload")
    assert isinstance(lease, WorkerLease)
    assert store.borrow(key, lease) == "secret-payload"

    wrong_key_borrow = store.borrow(other_key, lease)
    assert isinstance(wrong_key_borrow, EphemeralReason) and wrong_key_borrow.code == "unauthorized"

    forged = WorkerLease(key=key, lease_token="forged", issued_at=100.0)
    forged_borrow = store.borrow(key, forged)
    assert isinstance(forged_borrow, EphemeralReason) and forged_borrow.code == "unauthorized"

    now[0] = 100.4
    receipt = store.release(key, terminal_at=100.0)
    assert isinstance(receipt, CleanupReceipt)
    assert receipt.outcome == "on_time"
    assert store.unresolved_keys() == frozenset()

    after_release = store.borrow(key, lease)
    assert isinstance(after_release, EphemeralReason) and after_release.code == "unauthorized"

    # Late violation when elapsed time from terminal_at exceeds MAX_RETENTION_TIME.
    key_late = CheckKey(session_id=uuid.uuid4(), req_id=uuid.uuid4())
    assert isinstance(store.hold(key_late, "secret-2"), WorkerLease)
    now[0] = 102.5
    late_receipt = store.release(key_late, terminal_at=100.0)
    assert isinstance(late_receipt, CleanupReceipt)
    assert late_receipt.outcome == "late_violation"


def test_request_coordinator_capacity_isolation_and_expiry() -> None:
    """M5 enforces ``P + |W| < MAX_CONCURRENT_REQS``, session isolation, and record expiry."""
    now = [10.0]
    coord = RequestCoordinator(clock=lambda: now[0])
    session_a = uuid.uuid4()
    session_b = uuid.uuid4()

    req_first = AnalyzeRequest(
        req_id=uuid.uuid4(), session_id=session_a, modality="text", payload=SAMPLE_TEXT
    )
    uninit = coord.admit(CheckKey(session_a, req_first.req_id), req_first)
    assert isinstance(uninit, CoordinatorReason) and uninit.code == "not_initialized"

    assert coord.initialize(CoordinatorConfig()) is None
    assert coord.ready

    admitted_keys: list[CheckKey] = []
    for _ in range(MAX_CONCURRENT_REQS):
        req = AnalyzeRequest(
            req_id=uuid.uuid4(), session_id=session_a, modality="text", payload=SAMPLE_TEXT
        )
        key = CheckKey(session_a, req.req_id)
        resp = coord.admit(key, req)
        assert isinstance(resp, AnalyzeResponse) and resp.status == "pending"
        admitted_keys.append(key)

    assert coord.occupied_slots == MAX_CONCURRENT_REQS
    assert not coord.has_capacity

    overflow_req = AnalyzeRequest(
        req_id=uuid.uuid4(), session_id=session_a, modality="text", payload=SAMPLE_TEXT
    )
    busy = coord.admit(CheckKey(session_a, overflow_req.req_id), overflow_req)
    assert isinstance(busy, CoordinatorReason) and busy.code == "busy"

    # Foreign session cannot inspect or cancel session_a's check.
    first_key = admitted_keys[0]
    foreign_status = coord.status(session_b, first_key.req_id)
    assert isinstance(foreign_status, CoordinatorReason) and foreign_status.code == "unauthorized"

    # Owner can cancel; terminal records absorb late events and expire after delivery age.
    cancelled = coord.cancel(session_a, first_key.req_id)
    assert isinstance(cancelled, AnalyzeResponse) and cancelled.status == "cancelled"

    late_event = WorkEvent(
        kind="detector_result",
        key=first_key,
        capability_token="cap",
        response=assess(
            first_key.req_id, "text", [DetectorOutput(track="ai_text", model_version="v1")]
        ),
    )
    after_late = coord.advance(first_key, late_event)
    assert isinstance(after_late, AnalyzeResponse) and after_late.status == "cancelled"

    now[0] += MAX_DELIVERY_RECORD_AGE
    expired = coord.status(session_a, first_key.req_id)
    assert isinstance(expired, CoordinatorReason) and expired.code == "unauthorized"
