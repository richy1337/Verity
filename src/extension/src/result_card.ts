/**
 * M3: Result card pure state machine.
 *
 * Enforces INV1 (5-state lifecycle distinct from pre-admission rejection),
 * INV2 (never map pending/inconclusive/failed/cancelled or malformed completed
 * responses to a safe verdict), and INV3 (strict req_id + session_id binding
 * and suppression of stale, mismatched, or post-cancel replies).
 *
 * TODO(#111): Wire structured track cards, source-tagged evidence chips, and
 * false-positive warnings in the Side Panel renderer.
 * TODO(#112): Add full keyboard navigation, ARIA live-region announcements,
 * and WCAG contrast verification for all card states.
 */

import { LIMIT_NO_GUARANTEE } from "./constants.js";
import type {
  AnalyzeResponse,
  CardStatus,
  CardViewState,
  RejectionReason,
  RequestKey,
  RequestStatus,
  Signal,
  SignalDirection,
  SignalSource,
  TrackAssessment,
  TrackName,
  TrackStatus,
} from "./types.js";

const VALID_REQUEST_STATUSES: ReadonlySet<RequestStatus> = new Set([
  "pending",
  "completed",
  "inconclusive",
  "failed",
  "cancelled",
]);

const TERMINAL_STATUSES: ReadonlySet<CardStatus> = new Set([
  "completed",
  "inconclusive",
  "failed",
  "cancelled",
  "rejected",
]);

const VALID_SIGNAL_SOURCES: ReadonlySet<SignalSource> = new Set([
  "observed_signal",
  "external_reference",
  "inference",
]);

const VALID_TRACK_NAMES: ReadonlySet<TrackName> = new Set([
  "ai_text",
  "fraud_risk",
  "image_provenance",
]);

const VALID_TRACK_STATUSES: ReadonlySet<TrackStatus> = new Set([
  "completed",
  "inconclusive",
]);

const VALID_DIRECTIONS: ReadonlySet<SignalDirection> = new Set([
  "higher",
  "lower",
  "none",
]);

export interface CardTransitionResult {
  state: CardViewState;
  accepted: boolean;
  reason?: string;
}

function serializeKey(key: RequestKey): string {
  return `${key.session_id}:${key.req_id}`;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isValidSignal(signal: unknown): signal is Signal {
  if (!signal || typeof signal !== "object") {
    return false;
  }
  const s = signal as Record<string, unknown>;
  return (
    isNonEmptyString(s["signal_id"]) &&
    typeof s["source"] === "string" &&
    VALID_SIGNAL_SOURCES.has(s["source"] as SignalSource) &&
    isNonEmptyString(s["locator"]) &&
    isNonEmptyString(s["summary"])
  );
}

function isValidTrack(track: unknown): track is TrackAssessment {
  if (!track || typeof track !== "object") {
    return false;
  }
  const t = track as Record<string, unknown>;
  if (
    typeof t["track"] !== "string" ||
    !VALID_TRACK_NAMES.has(t["track"] as TrackName) ||
    typeof t["status"] !== "string" ||
    !VALID_TRACK_STATUSES.has(t["status"] as TrackStatus) ||
    typeof t["direction"] !== "string" ||
    !VALID_DIRECTIONS.has(t["direction"] as SignalDirection) ||
    !isNonEmptyString(t["summary_label"]) ||
    !isNonEmptyString(t["uncertainty"]) ||
    !Array.isArray(t["signals"]) ||
    !Array.isArray(t["limitations"]) ||
    !Array.isArray(t["verification_steps"])
  ) {
    return false;
  }
  if (
    t["calibrated_score"] !== undefined &&
    t["calibrated_score"] !== null &&
    (typeof t["calibrated_score"] !== "number" ||
      !Number.isFinite(t["calibrated_score"]) ||
      t["calibrated_score"] < 0 ||
      t["calibrated_score"] > 1)
  ) {
    return false;
  }
  return (
    t["signals"].every(isValidSignal) &&
    t["limitations"].every(isNonEmptyString) &&
    t["verification_steps"].every(isNonEmptyString)
  );
}

/**
 * Validates that a `completed` response satisfies FR3/FR5/FR7/INV2 structural
 * requirements. Malformed `completed` payloads are coerced to local `failed`
 * with zero verdict (MIS M3).
 */
export function isValidCompletedResponse(response: AnalyzeResponse): boolean {
  if (!isNonEmptyString(response.summary_label)) {
    return false;
  }
  if (!isNonEmptyString(response.uncertainty)) {
    return false;
  }
  if (
    !Array.isArray(response.limitations) ||
    response.limitations.length === 0 ||
    !response.limitations.every(isNonEmptyString)
  ) {
    return false;
  }
  if (
    !Array.isArray(response.verification_steps) ||
    response.verification_steps.length === 0 ||
    !response.verification_steps.every(isNonEmptyString)
  ) {
    return false;
  }
  if (
    !Array.isArray(response.signals) ||
    !response.signals.every(isValidSignal)
  ) {
    return false;
  }
  if (
    !Array.isArray(response.tracks) ||
    !response.tracks.every(isValidTrack)
  ) {
    return false;
  }

  const hasTrackSignals = response.tracks.some((t) => t.signals.length > 0);
  if (response.signals.length === 0 && !hasTrackSignals) {
    return false;
  }

  return true;
}

function buildLocalFailedResponse(key: RequestKey): AnalyzeResponse {
  return {
    req_id: key.req_id,
    session_id: key.session_id,
    status: "failed",
    summary_label: "The check could not be completed",
    uncertainty:
      "The received assessment was incomplete or malformed. No verdict was shown.",
    tracks: [],
    signals: [],
    limitations: [LIMIT_NO_GUARANTEE],
    verification_steps: [
      "Retry the check or verify the content directly from its original source.",
    ],
  };
}

/**
 * Creates a clean initial Result Card view state.
 */
export function createInitialCardState(): CardViewState {
  return {
    activeKey: null,
    status: "idle",
    response: null,
    rejection: null,
    cancelledKeys: new Set<string>(),
  };
}

/**
 * MIS M3 `start`: binds a fresh (req_id, session_id) key, clears all previous
 * evidence/rejections, and enters `pending`.
 */
export function start(
  state: CardViewState,
  key: RequestKey,
): CardTransitionResult {
  if (!isNonEmptyString(key.req_id) || !isNonEmptyString(key.session_id)) {
    return {
      state,
      accepted: false,
      reason: "invalid_key",
    };
  }

  return {
    state: {
      activeKey: { req_id: key.req_id, session_id: key.session_id },
      status: "pending",
      response: null,
      rejection: null,
      cancelledKeys: new Set(state.cancelledKeys),
    },
    accepted: true,
  };
}

/**
 * MIS M3 `accept`: accepts an update ONLY when req_id + session_id match the
 * active key, the key has not been cancelled, and the current view is not
 * already terminal. Malformed `completed` replies degrade to local `failed`.
 */
export function accept(
  state: CardViewState,
  response: AnalyzeResponse,
): CardTransitionResult {
  if (!state.activeKey) {
    return { state, accepted: false, reason: "no_active_request" };
  }

  const keyToken = serializeKey(state.activeKey);
  if (state.cancelledKeys.has(keyToken)) {
    return { state, accepted: false, reason: "already_cancelled" };
  }

  if (TERMINAL_STATUSES.has(state.status)) {
    return { state, accepted: false, reason: "already_terminal" };
  }

  // Strict INV3 binding: both req_id and session_id must match the active request.
  if (
    response.req_id !== state.activeKey.req_id ||
    !isNonEmptyString(response.session_id) ||
    response.session_id !== state.activeKey.session_id
  ) {
    return { state, accepted: false, reason: "mismatched_key" };
  }

  if (!VALID_REQUEST_STATUSES.has(response.status)) {
    return {
      state: {
        ...state,
        status: "failed",
        response: buildLocalFailedResponse(state.activeKey),
        rejection: null,
      },
      accepted: true,
      reason: "malformed_status_coerced_to_failed",
    };
  }

  if (response.status === "pending") {
    return {
      state: {
        ...state,
        status: "pending",
        response: null,
        rejection: null,
      },
      accepted: true,
    };
  }

  if (response.status === "completed" && !isValidCompletedResponse(response)) {
    return {
      state: {
        ...state,
        status: "failed",
        response: buildLocalFailedResponse(state.activeKey),
        rejection: null,
      },
      accepted: true,
      reason: "malformed_completed_coerced_to_failed",
    };
  }

  return {
    state: {
      ...state,
      status: response.status,
      response,
      rejection: null,
    },
    accepted: true,
  };
}

/**
 * MIS M3 `reject`: renders a corrective pre-admission rejection reason for the
 * active check without creating a service verdict. Unmatched keys are ignored.
 */
export function reject(
  state: CardViewState,
  key: RequestKey,
  reason: RejectionReason,
): CardTransitionResult {
  if (
    !state.activeKey ||
    state.activeKey.req_id !== key.req_id ||
    state.activeKey.session_id !== key.session_id
  ) {
    return { state, accepted: false, reason: "mismatched_key" };
  }

  if (TERMINAL_STATUSES.has(state.status)) {
    return { state, accepted: false, reason: "already_terminal" };
  }

  return {
    state: {
      ...state,
      status: "rejected",
      response: null,
      rejection: { code: reason.code, message: reason.message },
    },
    accepted: true,
  };
}

/**
 * MIS M3 `cancel`: for an active `pending` check, sets the local cancellation
 * marker, clears any assessment fields, and transitions to `cancelled` so all
 * late replies for that key are suppressed (INV3 / FR11).
 */
export function cancel(
  state: CardViewState,
  key: RequestKey,
): CardTransitionResult {
  if (
    !state.activeKey ||
    state.activeKey.req_id !== key.req_id ||
    state.activeKey.session_id !== key.session_id
  ) {
    return { state, accepted: false, reason: "mismatched_key" };
  }

  if (state.status !== "pending") {
    return { state, accepted: false, reason: "not_pending" };
  }

  const nextCancelled = new Set(state.cancelledKeys);
  nextCancelled.add(serializeKey(key));

  return {
    state: {
      activeKey: state.activeKey,
      status: "cancelled",
      response: null,
      rejection: null,
      cancelledKeys: nextCancelled,
    },
    accepted: true,
  };
}
