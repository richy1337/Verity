"""M6 temporary content store scaffold (MIS M6, PR #97).

Controls worker access to transient user content via unforgeable ``WorkerLease``
capabilities and tracks logical reference release against ``MAX_RETENTION_TIME``.
Zero raw payloads are ever persisted to disk or logs (FR9, NFR4, SR8, H4).

TODO(#114): integrate live worker process handles, forced-termination retries, and
monotonic-clock cleanup monitoring with the M5 RequestCoordinator.
"""

from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from backend.constants import MAX_RETENTION_TIME

ReleaseOutcome = Literal["on_time", "unresolved", "late_violation"]
EphemeralErrorCode = Literal[
    "not_initialized",
    "invalid_state",
    "unauthorized",
    "cleanup_violation",
]


@dataclass(frozen=True)
class CheckKey:
    """Pair of authenticated session identity and fresh UUIDv4 request identifier.

    Why: a request ID alone grants no access; every lookup binds both components (SR7, H8).
    """

    session_id: UUID
    req_id: UUID


@dataclass(frozen=True)
class WorkerLease:
    """Opaque, request-scoped capability authorizing one worker to borrow transient content."""

    key: CheckKey
    lease_token: str
    issued_at: float


@dataclass(frozen=True)
class CleanupReceipt:
    """Auditable receipt of logical cleanup for one check key (contains no raw content).

    Matches the three MIS M6 ``release`` outcomes (PR #97):
    - ``on_time``: worker exited and references dropped within ``MAX_RETENTION_TIME``.
    - ``unresolved``: worker had not yet exited by the bound; key remains in ``U``.
    - ``late_violation``: repeated release confirmed worker exit after the bound.
    """

    key: CheckKey
    terminal_at: float
    completed_at: float
    outcome: ReleaseOutcome
    elapsed_s: float


@dataclass(frozen=True)
class EphemeralReason:
    """Safe refusal or violation reason from M6; never contains raw payload content."""

    code: EphemeralErrorCode
    message: str


@dataclass
class _LeaseRecord:
    """Internal M6 state entry tracking one check's transient payload reference."""

    lease_token: str
    item: object | None
    closed: bool = False


class EphemeralStore(Protocol):
    """Typed protocol for MIS M6 temporary content lifecycle operations."""

    def initialize(self, retention_bound_s: float = MAX_RETENTION_TIME) -> EphemeralReason | None:
        """Initialize the store once with an immutable retention bound."""
        ...

    def hold(self, key: CheckKey, item: object) -> WorkerLease | EphemeralReason:
        """Register one validated item for a fresh key and return its worker lease."""
        ...

    def borrow(self, key: CheckKey, lease: WorkerLease) -> object | EphemeralReason:
        """Borrow the held item only with a live lease matching ``key``."""
        ...

    def release(self, key: CheckKey, terminal_at: float) -> CleanupReceipt | EphemeralReason:
        """Revoke the lease, drop item references, and measure exit from ``terminal_at``."""
        ...

    def unresolved_keys(self) -> frozenset[CheckKey]:
        """Return the set ``U`` of closed keys whose request-owned worker has not exited."""
        ...


class InMemoryEphemeralStore:
    """In-memory M6 scaffold satisfying ``EphemeralStore`` without disk persistence.

    TODO(#114): attach request-owned subprocess/worker handles to ``hold``/``release`` so
    still-running workers return ``EphemeralReason("cleanup_violation", ...)`` with ``key``
    held in ``U`` until a cleanup retry confirms worker exit (producing ``late_violation``).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ready = False
        self._retention_bound_s = MAX_RETENTION_TIME
        self._records: dict[CheckKey, _LeaseRecord] = {}
        self._unresolved: set[CheckKey] = set()

    @property
    def ready(self) -> bool:
        """Whether ``initialize`` has completed."""
        return self._ready

    def initialize(self, retention_bound_s: float = MAX_RETENTION_TIME) -> EphemeralReason | None:
        """Establish empty lease state and fix the retention bound."""
        if self._ready:
            return EphemeralReason("invalid_state", "Ephemeral store is already initialized.")
        if retention_bound_s <= 0:
            return EphemeralReason("invalid_state", "Retention bound must be positive.")
        self._retention_bound_s = retention_bound_s
        self._records = {}
        self._unresolved = set()
        self._ready = True
        return None

    def hold(self, key: CheckKey, item: object) -> WorkerLease | EphemeralReason:
        """Store a transient reference for a fresh key and issue its worker lease."""
        if not self._ready:
            return EphemeralReason("not_initialized", "Ephemeral store is not initialized.")
        if key in self._records:
            return EphemeralReason("invalid_state", "Check key is already registered or closed.")
        token = secrets.token_urlsafe(24)
        self._records[key] = _LeaseRecord(lease_token=token, item=item, closed=False)
        return WorkerLease(key=key, lease_token=token, issued_at=self._clock())

    def borrow(self, key: CheckKey, lease: WorkerLease) -> object | EphemeralReason:
        """Return the held item only when ``lease`` is live and matches ``key``."""
        if not self._ready:
            return EphemeralReason("not_initialized", "Ephemeral store is not initialized.")
        record = self._records.get(key)
        unauthorized = EphemeralReason("unauthorized", "Worker lease is invalid or revoked.")
        if record is None or record.closed or lease.key != key:
            return unauthorized
        if not hmac.compare_digest(record.lease_token, lease.lease_token):
            return unauthorized
        return record.item

    def release(self, key: CheckKey, terminal_at: float) -> CleanupReceipt | EphemeralReason:
        """Revoke the lease, drop item references, and report cleanup outcome.

        Measures elapsed time from ``terminal_at`` (the recorded local terminal decision
        instant), never from the later cleanup call time (MIS M6).

        TODO(#114): terminate the bound worker handle, keep ``key`` in ``self._unresolved``
        when the worker has not exited within ``self._retention_bound_s``, and return
        ``EphemeralReason("cleanup_violation", ...)`` until a retry observes worker exit.
        """
        if not self._ready:
            return EphemeralReason("not_initialized", "Ephemeral store is not initialized.")
        record = self._records.get(key)
        if record is None:
            return EphemeralReason("unauthorized", "Check key is unknown.")
        record.closed = True
        record.item = None
        completed_at = self._clock()
        elapsed_s = max(0.0, completed_at - terminal_at)
        was_unresolved = key in self._unresolved
        self._unresolved.discard(key)
        outcome: ReleaseOutcome
        if was_unresolved or elapsed_s > self._retention_bound_s:
            outcome = "late_violation"
        else:
            outcome = "on_time"
        return CleanupReceipt(
            key=key,
            terminal_at=terminal_at,
            completed_at=completed_at,
            outcome=outcome,
            elapsed_s=elapsed_s,
        )

    def unresolved_keys(self) -> frozenset[CheckKey]:
        """Return the unresolved key set ``U``."""
        return frozenset(self._unresolved)
