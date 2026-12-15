/**
 * Canonical constants mirroring SRS Table 6, MIS TblConstants, and src/backend/constants.py.
 * Import these everywhere; never hardcode threshold literals.
 */

// Input validation bounds (SRS Table 6 / MIS M4)
export const MIN_TEXT_LENGTH = 150; // Unicode code points, inclusive
export const MAX_TEXT_LENGTH = 10_000; // Unicode code points, inclusive
export const MAX_IMAGE_SIZE = 10_000_000; // bytes (10.0 MB decimal)
export const MIN_IMAGE_DIM = 64; // pixels per axis, inclusive
export const MAX_IMAGE_DIM = 4096; // pixels per axis, inclusive

// Latency & coordination bounds (SRS Table 6 / MIS M1, M3, M5)
export const MAX_UI_RENDER_LATENCY = 500; // milliseconds
export const MAX_CANCEL_UI_LATENCY = 200; // milliseconds
export const MAX_RESPONSE_TIME = 10; // seconds from service admission

// Local Rev 0 backend defaults (loopback only per manifest host_permissions)
export const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

// Restricted browser schemes where extension DOM capture is disallowed (M1 / FR1)
export const RESTRICTED_URL_PREFIXES = [
  "chrome://",
  "chrome-extension://",
  "edge://",
  "about:",
] as const;

// Mandatory non-guarantee & image provenance disclosures (FR5, SR3, M3, M8)
export const LIMIT_NO_GUARANTEE =
  "This assessment does not guarantee authenticity or prove fraud.";

export const IMAGE_PROVENANCE_DISCLOSURE =
  "Statistical AI-image classification is retired due to high false-positive rates on authentic images. Verity inspects local C2PA Content Credentials and EXIF metadata; missing metadata does not prove generation or manipulation. Optional external SynthID checks require explicit per-request consent and transmitted bytes cannot be recalled.";

export const SYNTHID_MANUAL_URL = "https://synthid.com";
