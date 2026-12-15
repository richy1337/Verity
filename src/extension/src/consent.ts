/**
 * M2: Selection and consent.
 *
 * Performs modality bounds pre-checks using Unicode code points, enforces
 * default-off FR8 external SynthID consent and Fraud Option A bare-hostname
 * consent, and builds single-use AnalyzeRequest payloads that release staging
 * references on dispatch or discard.
 */

import {
  IMAGE_PROVENANCE_DISCLOSURE,
  MAX_IMAGE_SIZE,
  MAX_TEXT_LENGTH,
  MIN_TEXT_LENGTH,
} from "./constants.js";
import type {
  AnalyzeRequest,
  ConsentOptions,
  ConsentPreview,
  Modality,
  RejectionReason,
} from "./types.js";

/**
 * Counts Unicode code points (NOT UTF-16 code units), matching Python `len(str)`
 * and SRS Table 6 / M4 validation rules. Surrogate-pair emoji count as 1.
 */
export function countCodePoints(text: string): number {
  return [...text].length;
}

/**
 * Pre-checks text length against SRS bounds before dispatch.
 * Does not replace authoritative backend M4 validation.
 */
export function precheckTextBounds(text: string): RejectionReason | null {
  if (text.trim().length === 0) {
    return {
      code: "empty_text",
      message: "Please select non-empty text before requesting an assessment.",
    };
  }

  const length = countCodePoints(text);
  if (length < MIN_TEXT_LENGTH) {
    return {
      code: "text_too_short",
      message: `Selected text must be at least ${MIN_TEXT_LENGTH} characters (got ${length}).`,
    };
  }
  if (length > MAX_TEXT_LENGTH) {
    return {
      code: "text_too_long",
      message: `Selected text must be at most ${MAX_TEXT_LENGTH} characters (got ${length}).`,
    };
  }
  return null;
}

/**
 * Pre-checks decoded image byte size against MAX_IMAGE_SIZE (10.0 MB).
 */
export function precheckImageBounds(
  byteLength: number,
): RejectionReason | null {
  if (!Number.isFinite(byteLength) || byteLength <= 0) {
    return {
      code: "empty_image",
      message: "The selected image appears empty or could not be read.",
    };
  }
  if (byteLength > MAX_IMAGE_SIZE) {
    return {
      code: "image_too_large",
      message: "Images must be 10.0 MB or smaller.",
    };
  }
  return null;
}

/**
 * Estimates decoded byte length from a base64 string (with or without data URL prefix).
 */
export function estimateBase64ByteLength(payload: string): number {
  const commaIdx = payload.indexOf(",");
  const raw = (commaIdx >= 0 ? payload.slice(commaIdx + 1) : payload).replace(
    /\s+/g,
    "",
  );
  if (raw.length === 0) {
    return 0;
  }
  let padding = 0;
  if (raw.endsWith("==")) {
    padding = 2;
  } else if (raw.endsWith("=")) {
    padding = 1;
  }
  return Math.max(0, Math.floor((raw.length * 3) / 4) - padding);
}

/**
 * Extracts a bare RFC-1123/IDNA hostname for Fraud Option A (never full URL,
 * path, query, fragment, userinfo, or port). Returns null if invalid.
 */
export function sanitizePageHostname(
  rawUrlOrHost: string | null | undefined,
): string | null {
  if (!rawUrlOrHost) {
    return null;
  }
  const trimmed = rawUrlOrHost.trim();
  if (trimmed.length === 0) {
    return null;
  }

  let candidate: string;
  if (trimmed.includes("://")) {
    try {
      const parsed = new URL(trimmed);
      candidate = parsed.hostname;
    } catch {
      return null;
    }
  } else {
    // Reject paths, queries, userinfo, whitespace, or ports on bare hostnames.
    if (/[\s/?#@:]/.test(trimmed)) {
      return null;
    }
    candidate = trimmed.toLowerCase();
  }

  if (candidate.length === 0 || candidate.length > 253) {
    return null;
  }
  const labels = candidate.split(".");
  const labelPattern = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i;
  if (labels.some((label) => !labelPattern.test(label))) {
    return null;
  }
  return candidate.toLowerCase();
}

/**
 * Returns strict default-off consent options (FR8 & Fraud Option A).
 */
export function defaultConsentOptions(): ConsentOptions {
  return {
    include_page_hostname: false,
    consent_external_synthid: false,
  };
}

export interface StagedSelectionInput {
  req_id: string;
  session_id: string;
  modality: Modality;
  payload: string;
  imageByteLength?: number;
  pageUrlOrHostname?: string | null;
}

export type ConsentResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: RejectionReason };

/**
 * Single-use staged consent draft (MIS M2).
 *
 * Holds the unsent selection until `authorize` or `discard` is called once.
 * After dispatch or discard, internal payload references are cleared so the
 * consent cannot be replayed or retained.
 *
 * TODO(#110): Bind staged drafts per browser tab/view ID and invalidate on navigation.
 */
export class ConsentDraft {
  private readonly reqId: string;
  private readonly sessionId: string;
  private readonly modality: Modality;
  private payload: string | null;
  private readonly sanitizedHostname: string | null;
  private options: ConsentOptions;
  private consumed = false;

  private constructor(
    reqId: string,
    sessionId: string,
    modality: Modality,
    payload: string,
    sanitizedHostname: string | null,
  ) {
    this.reqId = reqId;
    this.sessionId = sessionId;
    this.modality = modality;
    this.payload = payload;
    this.sanitizedHostname = sanitizedHostname;
    this.options = defaultConsentOptions();
  }

  /**
   * Validates bounds and stages one selection with default-off consent flags.
   */
  static stage(input: StagedSelectionInput): ConsentResult<ConsentDraft> {
    if (!input.req_id || !input.session_id) {
      return {
        ok: false,
        error: {
          code: "invalid_request_key",
          message: "A fresh request ID and session ID are required.",
        },
      };
    }

    if (input.modality === "text") {
      const textError = precheckTextBounds(input.payload);
      if (textError) {
        return { ok: false, error: textError };
      }
    } else {
      const byteLength =
        input.imageByteLength ?? estimateBase64ByteLength(input.payload);
      const imageError = precheckImageBounds(byteLength);
      if (imageError) {
        return { ok: false, error: imageError };
      }
    }

    const hostname = sanitizePageHostname(input.pageUrlOrHostname);
    return {
      ok: true,
      data: new ConsentDraft(
        input.req_id,
        input.session_id,
        input.modality,
        input.payload,
        hostname,
      ),
    };
  }

  isConsumed(): boolean {
    return this.consumed;
  }

  /**
   * Updates user-controlled consent toggles before authorization.
   * FR8 external SynthID consent is only applicable to images.
   */
  setOptions(partial: Partial<ConsentOptions>): ConsentResult<ConsentOptions> {
    if (this.consumed) {
      return {
        ok: false,
        error: {
          code: "consent_already_consumed",
          message:
            "This selection has already been dispatched or discarded. Start a new check.",
        },
      };
    }

    const nextIncludeHostname =
      partial.include_page_hostname ?? this.options.include_page_hostname;
    const nextSynthId =
      this.modality === "image"
        ? (partial.consent_external_synthid ??
          this.options.consent_external_synthid)
        : false;

    this.options = {
      include_page_hostname: Boolean(nextIncludeHostname),
      consent_external_synthid: Boolean(nextSynthId),
    };
    return { ok: true, data: { ...this.options } };
  }

  /**
   * Returns a safe preview of recipient, scope, and retention terms (MIS M2 preview).
   */
  preview(): ConsentResult<ConsentPreview> {
    if (this.consumed) {
      return {
        ok: false,
        error: {
          code: "consent_already_consumed",
          message: "Cannot preview a consumed or discarded selection.",
        },
      };
    }

    const useExternal =
      this.modality === "image" && this.options.consent_external_synthid;
    const hostnameToSend =
      this.modality === "text" && this.options.include_page_hostname
        ? this.sanitizedHostname
        : null;

    return {
      ok: true,
      data: {
        req_id: this.reqId,
        session_id: this.sessionId,
        modality: this.modality,
        recipient: useExternal
          ? "Local Verity service + External SynthID verification provider (Vertex AI)"
          : "Local Verity service (localhost only)",
        external_route_eligible: this.modality === "image",
        include_page_hostname: hostnameToSend !== null,
        page_hostname: hostnameToSend,
        consent_external_synthid: useExternal,
        retention_notice:
          "Verity stores zero raw user content persistently and releases transient buffers within 1.0 s of completion.",
        recall_limit_notice: useExternal
          ? IMAGE_PROVENANCE_DISCLOSURE
          : "No third-party provider will receive this selection.",
      },
    };
  }

  /**
   * Single-use authorization: builds the AnalyzeRequest and immediately clears
   * the staged payload reference (MIS M2 authorize).
   */
  authorize(): ConsentResult<AnalyzeRequest> {
    if (this.consumed || this.payload === null) {
      return {
        ok: false,
        error: {
          code: "consent_already_consumed",
          message:
            "Single-use authorization has already been consumed. Start a fresh selection.",
        },
      };
    }

    const payload = this.payload;
    this.payload = null;
    this.consumed = true;

    const pageHostname =
      this.modality === "text" && this.options.include_page_hostname
        ? this.sanitizedHostname
        : null;

    const consentExternalSynthId =
      this.modality === "image" ? this.options.consent_external_synthid : false;

    return {
      ok: true,
      data: {
        req_id: this.reqId,
        session_id: this.sessionId,
        modality: this.modality,
        payload,
        page_hostname: pageHostname,
        consent_external_synthid: consentExternalSynthId,
      },
    };
  }

  /**
   * Discards the staged selection and clears the payload reference (MIS M2 discard).
   */
  discard(): void {
    this.payload = null;
    this.consumed = true;
  }
}

/**
 * Convenience helper for single-use request payload construction with default-off consent.
 */
export function buildConsentPayload(
  input: StagedSelectionInput,
  options: Partial<ConsentOptions> = {},
): ConsentResult<AnalyzeRequest> {
  const staged = ConsentDraft.stage(input);
  if (!staged.ok) {
    return staged;
  }
  const updated = staged.data.setOptions(options);
  if (!updated.ok) {
    return updated;
  }
  return staged.data.authorize();
}
