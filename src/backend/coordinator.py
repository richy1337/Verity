"""M5 request coordinator scaffold (MIS M5, SRS S.9.1, PR #97).

Serializes request admission, bounded concurrency (``P + |W| < MAX_CONCURRENT_REQS``),
5-state atomic lifecycle transitions, session-scoped status queries, and safe
``MAX_DELIVERY_RECORD_AGE`` record expiry without retaining raw payloads.

TODO(#114): wire live M4 admission validation, M6 worker-lease/process supervision,
one-shot deadline and cleanup-retry timers, and HTTP 503 burst refusal into FastAPI.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from backend.constants import (
    MAX_CONCURRENT_REQS,
    MAX_DELIVERY_RECORD_AGE,
    MAX_RESPONSE_TIME,
)
from backend.ephemeral import CheckKey, EphemeralStore
from backend.schemas import AnalyzeRequest, AnalyzeResponse, RequestStatus

CoordinatorReasonCode = Literal[
    "not_initialized",
    "invalid_state",
    "invalid_input",
    "busy",
    "unauthorized",
    "timeout",
    "dependency_failure",
    "cleanup_violation",
]
WorkEventKind = Literal[
    "detector_result",
    "timeout",
    "dependency_error",
    "cancel_accepted",
    "cleanup_retry",
]
TERMINAL_STATUSES: frozenset[RequestStatus] = frozenset(
    {"completed", "inconclusive", "failed", "cancelled"}
)


@dataclass(frozen=True)
class CoordinatorConfig:
    """Immutable M5 configuration fixed at initialization."""

    max_concurrent_reqs: int = MAX_CONCURRENT_REQS
    max_response_time_s: float = MAX_RESPONSE_TIME
    max_delivery_record_age_s: int = MAX_DELIVERY_RECORD_AGE


@dataclass(frozen=True)
class CoordinatorReason:
    """Safe failure or refusal reason from M5; never discloses another session's state."""

    code: CoordinatorReasonCode
    message: str


@dataclass(frozen=True)
class WorkEvent:
    """Trusted internal event delivered by a worker, cancellation handler, or timer."""

    kind: WorkEventKind
    key: CheckKey
    capability_token: str
    response: AnalyzeResponse | None = None
    reason: CoordinatorReason | None = None


@dataclass(frozen=True)
class LifecycleGuard:
    """Five Boolean guards ``(c, d, e, a, v)`` governing SRS S.9.1 / MIS ``TblLifecycle``."""

    cancelled: bool
    deadline_reached: bool
    dependency_error: bool
    work_resolved: bool
    assessment_valid: bool


def evaluate_lifecycle(guard: LifecycleGuard) -> RequestStatus:
    """Evaluate the 5-row disjoint, total lifecycle partition from SRS S.9.1.

    Precedence: cancellation > deadline/dependency error > pending > inconclusive/completed.
    """
    if guard.cancelled:
        return "cancelled"
    if guard.deadline_reached or guard.dependency_error:
        return "failed"
    if not guard.work_resolved:
        return "pending"
    if not guard.assessment_valid:
        return "inconclusive"
    return "completed"


@dataclass
class RequestRecord:
    """Safe per-request lifecycle and delivery metadata stored in M5 (no raw payload)."""

    key: CheckKey
    status: RequestStatus
    admitted_at: float
    deadline_at: float
    latest_update: AnalyzeResponse
    terminal_at: float | None = None
    expires_at: float | None = None


class RequestCoordinator:
    """Typed M5 RequestCoordinator skeleton matching MIS M5 state and operations.

    Tracks pending records ``P`` and withheld cleanup-violation keys ``W`` so
    admission enforces ``P + |W| < max_concurrent_reqs`` (PR #97).

    TODO(#114): connect ``admit``, ``advance``, ``cancel``, and ``status`` to async
    subprocess workers, one-shot deadline timers, M6 ``release`` retries, and
    ``/api/v1/analyze``, ``/api/v1/status``, and ``/api/v1/cancel`` routes.
    """

    def __init__(
        self,
        ephemeral_store: EphemeralStore | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ephemeral_store = ephemeral_store
        self._clock = clock
        self._ready = False
        self._config = CoordinatorConfig()
        self._records: dict[CheckKey, RequestRecord] = {}
        self._withheld_slots: set[CheckKey] = set()

    @property
    def ready(self) -> bool:
        """Whether ``initialize`` has completed."""
        return self._ready

    @property
    def config(self) -> CoordinatorConfig:
        """Immutable coordinator configuration."""
        return self._config

    @property
    def pending_count(self) -> int:
        """Count ``P`` of currently pending admitted requests."""
        return sum(1 for record in self._records.values() if record.status == "pending")

    @property
    def withheld_count(self) -> int:
        """Count ``|W|`` of terminal keys whose worker M6 has not yet confirmed exited."""
        return len(self._withheld_slots)

    @property
    def occupied_slots(self) -> int:
        """Total occupied concurrency slots ``P + |W|``."""
        return self.pending_count + self.withheld_count

    @property
    def has_capacity(self) -> bool:
        """True iff ``P + |W| < K`` allows admitting another request."""
        return self.occupied_slots < self._config.max_concurrent_reqs

    def initialize(self, config: CoordinatorConfig | None = None) -> CoordinatorReason | None:
        """Initialize M5 once with empty request/withheld maps and immutable config."""
        if self._ready:
            return CoordinatorReason("invalid_state", "Request coordinator is already initialized.")
        cfg = config or CoordinatorConfig()
        if cfg.max_concurrent_reqs < MAX_CONCURRENT_REQS:
            return CoordinatorReason(
                "invalid_state",
                f"Configured capacity must be at least {MAX_CONCURRENT_REQS}.",
            )
        if cfg.max_response_time_s <= 0 or cfg.max_delivery_record_age_s <= 0:
            return CoordinatorReason("invalid_state", "Timing bounds must be positive.")
        self._config = cfg
        self._records = {}
        self._withheld_slots = set()
        self._ready = True
        return None

    def admit(self, key: CheckKey, req: AnalyzeRequest) -> AnalyzeResponse | CoordinatorReason:
        """Check initialization, capacity (``P + |W| < K``), and key freshness, then admit.

        TODO(#114): run M4 validation, hold validated payload in M6, arm the one-shot
        deadline timer at ``admitted_at + MAX_RESPONSE_TIME``, and dispatch the worker.
        """
        if not self._ready:
            return CoordinatorReason("not_initialized", "Request coordinator is not initialized.")
        if key.req_id != req.req_id or (
            req.session_id is not None and req.session_id != key.session_id
        ):
            return CoordinatorReason("unauthorized", "Request key does not match session context.")
        if not self.has_capacity:
            return CoordinatorReason(
                "busy",
                "The analysis service is currently at capacity. Try again shortly.",
            )
        if key in self._records:
            return CoordinatorReason("invalid_state", "Request identifier is already in use.")

        now = self._clock()
        pending_update = AnalyzeResponse(
            req_id=key.req_id,
            session_id=key.session_id,
            status="pending",
            summary_label="Analysis in progress",
            uncertainty="The service is still processing this selection.",
        )
        self._records[key] = RequestRecord(
            key=key,
            status="pending",
            admitted_at=now,
            deadline_at=now + self._config.max_response_time_s,
            latest_update=pending_update,
        )
        return pending_update

    def advance(self, key: CheckKey, event: WorkEvent) -> AnalyzeResponse | CoordinatorReason:
        """Apply one trusted ``WorkEvent`` atomically to a pending request.

        TODO(#114): verify work capability token, evaluate ``evaluate_lifecycle``,
        disarm the deadline timer, invoke M6 ``release(key, terminal_at)``, manage
        ``_withheld_slots`` and cleanup-retry timers, and emit safe operational alerts.
        """
        if not self._ready:
            return CoordinatorReason("not_initialized", "Request coordinator is not initialized.")
        record = self._records.get(key)
        if record is None or event.key != key:
            return CoordinatorReason("unauthorized", "Request key is unknown or unauthorized.")
        if record.status in TERMINAL_STATUSES:
            return record.latest_update

        now = self._clock()
        if event.kind == "cancel_accepted":
            return self._finalize(
                record,
                now,
                AnalyzeResponse(
                    req_id=key.req_id,
                    session_id=key.session_id,
                    status="cancelled",
                    summary_label="Analysis cancelled",
                    uncertainty="The check was cancelled before completion.",
                ),
            )
        if event.kind in ("timeout", "dependency_error"):
            reason_msg = (
                event.reason.message
                if event.reason is not None
                else "The analysis could not be completed."
            )
            return self._finalize(
                record,
                now,
                AnalyzeResponse(
                    req_id=key.req_id,
                    session_id=key.session_id,
                    status="failed",
                    summary_label="The check could not be completed",
                    uncertainty=reason_msg,
                ),
            )
        if event.kind == "detector_result" and event.response is not None:
            return self._finalize(record, now, event.response)
        return record.latest_update

    def cancel(self, session_id: UUID, req_id: UUID) -> AnalyzeResponse | CoordinatorReason:
        """Cancel a pending check owned by ``session_id``; terminal records stay terminal.

        TODO(#114): forward cancellation to the active worker handle and trigger M6 release.
        """
        if not self._ready:
            return CoordinatorReason("not_initialized", "Request coordinator is not initialized.")
        key = CheckKey(session_id=session_id, req_id=req_id)
        record = self._records.get(key)
        if record is None or self._is_expired(record):
            return CoordinatorReason("unauthorized", "Request key is unknown or unauthorized.")
        if record.status in TERMINAL_STATUSES:
            return record.latest_update
        return self._finalize(
            record,
            self._clock(),
            AnalyzeResponse(
                req_id=key.req_id,
                session_id=key.session_id,
                status="cancelled",
                summary_label="Analysis cancelled",
                uncertainty="The check was cancelled by the user.",
            ),
        )

    def status(self, session_id: UUID, req_id: UUID) -> AnalyzeResponse | CoordinatorReason:
        """Return stored safe status metadata only to the owning session before expiry.

        Unknown, foreign, and expired keys return the exact same ``unauthorized`` reason
        so another session's activity is never disclosed (MIS M5, SR7).
        """
        if not self._ready:
            return CoordinatorReason("not_initialized", "Request coordinator is not initialized.")
        key = CheckKey(session_id=session_id, req_id=req_id)
        record = self._records.get(key)
        if record is None or self._is_expired(record):
            return CoordinatorReason("unauthorized", "Request key is unknown or unauthorized.")
        return record.latest_update

    def _finalize(
        self, record: RequestRecord, terminal_at: float, update: AnalyzeResponse
    ) -> AnalyzeResponse:
        """Record a terminal update and fix its ``MAX_DELIVERY_RECORD_AGE`` expiry."""
        record.status = update.status
        record.latest_update = update
        record.terminal_at = terminal_at
        record.expires_at = terminal_at + self._config.max_delivery_record_age_s
        return update

    def _is_expired(self, record: RequestRecord) -> bool:
        """True once a terminal delivery record reaches ``expires_at``."""
        return record.expires_at is not None and self._clock() >= record.expires_at
