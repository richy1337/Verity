/**
 * M1: Browser and host bridge.
 *
 * Isolates browser URL-scope guards and HTTP transport to the local Verity
 * FastAPI service. Never retries content transfer over an alternate route.
 */

import {
  DEFAULT_BACKEND_URL,
  MAX_RESPONSE_TIME,
  RESTRICTED_URL_PREFIXES,
} from "./constants.js";
import type {
  AnalyzeRequest,
  AnalyzeResponse,
  BridgeResult,
  HealthResponse,
  RejectionReason,
} from "./types.js";

export interface BridgeOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
  signal?: AbortSignal;
}

interface BackendErrorEnvelope {
  error?: {
    code?: unknown;
    message?: unknown;
    fields?: unknown;
  };
}

/**
 * Returns true if the URL belongs to a restricted browser scheme where content
 * capture is prohibited (chrome://, chrome-extension://, edge://, about:) or is
 * empty/missing.
 */
export function isRestrictedUrl(url: string | null | undefined): boolean {
  if (!url) {
    return true;
  }
  const normalized = url.trim().toLowerCase();
  if (normalized.length === 0) {
    return true;
  }
  return RESTRICTED_URL_PREFIXES.some((prefix) =>
    normalized.startsWith(prefix),
  );
}

function normalizeBaseUrl(baseUrl?: string): string {
  return (baseUrl ?? DEFAULT_BACKEND_URL).replace(/\/+$/, "");
}

function resolveFetch(fetchImpl?: typeof fetch): typeof fetch {
  return fetchImpl ?? globalThis.fetch;
}

function createCombinedSignal(
  timeoutMs: number,
  externalSignal?: AbortSignal,
): { signal: AbortSignal; cleanup: () => void } {
  const controller = new AbortController();
  const timer = setTimeout(() => {
    controller.abort(new DOMException("Request timed out", "TimeoutError"));
  }, timeoutMs);

  const onExternalAbort = (): void => {
    controller.abort(externalSignal?.reason);
  };

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      externalSignal?.removeEventListener("abort", onExternalAbort);
    },
  };
}

async function parseErrorEnvelope(
  response: Response,
  fallbackCode: string,
  fallbackMessage: string,
): Promise<RejectionReason> {
  try {
    const body = (await response.json()) as BackendErrorEnvelope;
    const code =
      typeof body?.error?.code === "string" && body.error.code.length > 0
        ? body.error.code
        : fallbackCode;
    const message =
      typeof body?.error?.message === "string" && body.error.message.length > 0
        ? body.error.message
        : fallbackMessage;
    return { code, message };
  } catch {
    return { code: fallbackCode, message: fallbackMessage };
  }
}

function classifyTransportError(err: unknown): RejectionReason {
  if (err instanceof DOMException && err.name === "AbortError") {
    return {
      code: "request_aborted",
      message: "The request was cancelled before a reply arrived.",
    };
  }
  if (err instanceof DOMException && err.name === "TimeoutError") {
    return {
      code: "request_timeout",
      message: "The local Verity service did not respond in time.",
    };
  }
  return {
    code: "network_error",
    message:
      "Unable to reach the local Verity service. Confirm it is running on localhost.",
  };
}

/**
 * Checks liveness of the local Verity backend via GET /healthz.
 */
export async function checkHealth(
  options: BridgeOptions = {},
): Promise<BridgeResult<HealthResponse>> {
  const url = `${normalizeBaseUrl(options.baseUrl)}/healthz`;
  const fetchFn = resolveFetch(options.fetchImpl);
  const { signal, cleanup } = createCombinedSignal(
    options.timeoutMs ?? 3000,
    options.signal,
  );

  try {
    const response = await fetchFn(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal,
    });

    if (!response.ok) {
      const error = await parseErrorEnvelope(
        response,
        "service_unhealthy",
        `Backend health check failed (HTTP ${response.status}).`,
      );
      return { ok: false, error, httpStatus: response.status };
    }

    const payload = (await response.json()) as Partial<HealthResponse>;
    if (typeof payload?.status !== "string" || payload.status.length === 0) {
      return {
        ok: false,
        error: {
          code: "invalid_health_response",
          message: "Backend health response was malformed.",
        },
        httpStatus: response.status,
      };
    }

    return { ok: true, data: { status: payload.status } };
  } catch (err) {
    return { ok: false, error: classifyTransportError(err) };
  } finally {
    cleanup();
  }
}

/**
 * Submits one user-authorized selection to POST /api/v1/analyze.
 * Never retries content transfer on failure (MIS M1).
 *
 * TODO(#110): Wire authenticated per-tab session token headers once M1 capture handoff lands.
 */
export async function submitAnalysis(
  request: AnalyzeRequest,
  options: BridgeOptions = {},
): Promise<BridgeResult<AnalyzeResponse>> {
  const url = `${normalizeBaseUrl(options.baseUrl)}/api/v1/analyze`;
  const fetchFn = resolveFetch(options.fetchImpl);
  const { signal, cleanup } = createCombinedSignal(
    options.timeoutMs ?? MAX_RESPONSE_TIME * 1000,
    options.signal,
  );

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (request.session_id) {
    headers["X-Verity-Session"] = request.session_id;
  }

  try {
    const response = await fetchFn(url, {
      method: "POST",
      headers,
      body: JSON.stringify(request),
      signal,
    });

    if (!response.ok) {
      const fallbackCode =
        response.status === 422
          ? "validation_rejected"
          : response.status === 503
            ? "service_busy"
            : "service_error";
      const fallbackMessage =
        response.status === 503
          ? "The analysis service is currently at capacity. Please try again shortly."
          : `Analysis request failed (HTTP ${response.status}).`;
      const error = await parseErrorEnvelope(
        response,
        fallbackCode,
        fallbackMessage,
      );
      return { ok: false, error, httpStatus: response.status };
    }

    const data = (await response.json()) as AnalyzeResponse;
    return { ok: true, data };
  } catch (err) {
    return { ok: false, error: classifyTransportError(err) };
  } finally {
    cleanup();
  }
}

/**
 * Sends a cancellation signal for an in-flight request to the backend coordinator (M5).
 *
 * TODO(#110): Align final cancel route contract once backend M5 (#114) exposes cancellation.
 */
export async function cancelAnalysis(
  reqId: string,
  sessionId?: string,
  options: BridgeOptions = {},
): Promise<BridgeResult<AnalyzeResponse>> {
  const url = `${normalizeBaseUrl(options.baseUrl)}/api/v1/analyze/${encodeURIComponent(reqId)}/cancel`;
  const fetchFn = resolveFetch(options.fetchImpl);
  const { signal, cleanup } = createCombinedSignal(
    options.timeoutMs ?? 3000,
    options.signal,
  );

  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (sessionId) {
    headers["X-Verity-Session"] = sessionId;
  }

  try {
    const response = await fetchFn(url, {
      method: "POST",
      headers,
      signal,
    });

    if (!response.ok) {
      const error = await parseErrorEnvelope(
        response,
        "cancel_failed",
        `Cancel request failed (HTTP ${response.status}).`,
      );
      return { ok: false, error, httpStatus: response.status };
    }

    const data = (await response.json()) as AnalyzeResponse;
    return { ok: true, data };
  } catch (err) {
    return { ok: false, error: classifyTransportError(err) };
  } finally {
    cleanup();
  }
}

/**
 * Polls safe non-payload delivery status for an admitted request from M5.
 *
 * TODO(#110): Align status polling route once backend M5 (#114) exposes GET /api/v1/analyze/{req_id}.
 */
export async function getStatus(
  reqId: string,
  sessionId?: string,
  options: BridgeOptions = {},
): Promise<BridgeResult<AnalyzeResponse>> {
  const url = `${normalizeBaseUrl(options.baseUrl)}/api/v1/analyze/${encodeURIComponent(reqId)}`;
  const fetchFn = resolveFetch(options.fetchImpl);
  const { signal, cleanup } = createCombinedSignal(
    options.timeoutMs ?? 3000,
    options.signal,
  );

  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (sessionId) {
    headers["X-Verity-Session"] = sessionId;
  }

  try {
    const response = await fetchFn(url, {
      method: "GET",
      headers,
      signal,
    });

    if (!response.ok) {
      const error = await parseErrorEnvelope(
        response,
        "status_unavailable",
        `Status lookup failed (HTTP ${response.status}).`,
      );
      return { ok: false, error, httpStatus: response.status };
    }

    const data = (await response.json()) as AnalyzeResponse;
    return { ok: true, data };
  } catch (err) {
    return { ok: false, error: classifyTransportError(err) };
  } finally {
    cleanup();
  }
}

/**
 * TODO(#110): Implement active-tab on-demand selection capture using chrome.scripting.executeScript.
 */
export async function readActiveTabSelection(
  _tabId: number,
  tabUrl: string | undefined,
): Promise<BridgeResult<string>> {
  if (isRestrictedUrl(tabUrl)) {
    return {
      ok: false,
      error: {
        code: "restricted_url",
        message:
          "Verity cannot inspect restricted browser pages (chrome://, edge://, about:, or extension pages).",
      },
    };
  }
  return {
    ok: false,
    error: {
      code: "not_implemented",
      message:
        "On-demand active-tab selection capture is scheduled for implementation in #110.",
    },
  };
}
