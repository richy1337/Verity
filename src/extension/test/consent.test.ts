import { describe, expect, it } from "vitest";

import {
  ConsentDraft,
  buildConsentPayload,
  countCodePoints,
  defaultConsentOptions,
  precheckImageBounds,
  precheckTextBounds,
  sanitizePageHostname,
} from "../src/consent.js";
import {
  MAX_IMAGE_SIZE,
  MAX_TEXT_LENGTH,
  MIN_TEXT_LENGTH,
} from "../src/constants.js";

const REQ_ID = "11111111-1111-4111-8111-111111111111";
const SESSION_ID = "22222222-2222-4222-8222-222222222222";

describe("M2 consent bounds & Unicode code-point counting", () => {
  it("counts surrogate-pair emoji as 1 code point, not 2 UTF-16 code units", () => {
    const emoji = "😀";
    expect(emoji.length).toBe(2); // UTF-16 code units
    expect(countCodePoints(emoji)).toBe(1); // Unicode code points

    // 149 emoji = 298 UTF-16 units (> 150) but only 149 Unicode code points (< 150)
    const underMin = emoji.repeat(MIN_TEXT_LENGTH - 1);
    expect(underMin.length).toBe((MIN_TEXT_LENGTH - 1) * 2);
    expect(precheckTextBounds(underMin)?.code).toBe("text_too_short");

    // 150 emoji = exactly MIN_TEXT_LENGTH code points -> accepted
    const exactMin = emoji.repeat(MIN_TEXT_LENGTH);
    expect(precheckTextBounds(exactMin)).toBeNull();

    // 10,000 emoji = exactly MAX_TEXT_LENGTH code points -> accepted
    const exactMax = emoji.repeat(MAX_TEXT_LENGTH);
    expect(precheckTextBounds(exactMax)).toBeNull();

    // 10,001 emoji -> rejected as too long
    const overMax = emoji.repeat(MAX_TEXT_LENGTH + 1);
    expect(precheckTextBounds(overMax)?.code).toBe("text_too_long");
  });

  it("rejects empty or whitespace-only text", () => {
    expect(precheckTextBounds("")?.code).toBe("empty_text");
    expect(precheckTextBounds("   \n\t  ".repeat(40))?.code).toBe("empty_text");
  });

  it("enforces MAX_IMAGE_SIZE byte boundaries", () => {
    expect(precheckImageBounds(0)?.code).toBe("empty_image");
    expect(precheckImageBounds(-10)?.code).toBe("empty_image");
    expect(precheckImageBounds(1024)).toBeNull();
    expect(precheckImageBounds(MAX_IMAGE_SIZE)).toBeNull();
    expect(precheckImageBounds(MAX_IMAGE_SIZE + 1)?.code).toBe(
      "image_too_large",
    );
  });

  it("sanitizes page URLs down to bare hostname only (Fraud Option A)", () => {
    expect(
      sanitizePageHostname("https://Example.COM/path?token=secret#frag"),
    ).toBe("example.com");
    expect(sanitizePageHostname("sub.bank-example.ca")).toBe(
      "sub.bank-example.ca",
    );
    expect(sanitizePageHostname("example.com/path")).toBeNull();
    expect(sanitizePageHostname("user@example.com")).toBeNull();
    expect(sanitizePageHostname("example.com:8443")).toBeNull();
    expect(sanitizePageHostname("")).toBeNull();
    expect(sanitizePageHostname(null)).toBeNull();
  });
});

describe("M2 FR8 default-off consent & single-use authorization", () => {
  it("defaults both consent_external_synthid and include_page_hostname to false", () => {
    const defaults = defaultConsentOptions();
    expect(defaults.consent_external_synthid).toBe(false);
    expect(defaults.include_page_hostname).toBe(false);
  });

  it("omits page_hostname and keeps consent_external_synthid false by default for text", () => {
    const text = "a".repeat(MIN_TEXT_LENGTH);
    const result = buildConsentPayload({
      req_id: REQ_ID,
      session_id: SESSION_ID,
      modality: "text",
      payload: text,
      pageUrlOrHostname: "https://news.example.org/article?id=42",
    });

    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.data.page_hostname).toBeNull();
      expect(result.data.consent_external_synthid).toBe(false);
    }
  });

  it("includes only bare hostname when Fraud Option A is opted in for text", () => {
    const text = "a".repeat(MIN_TEXT_LENGTH);
    const result = buildConsentPayload(
      {
        req_id: REQ_ID,
        session_id: SESSION_ID,
        modality: "text",
        payload: text,
        pageUrlOrHostname: "https://Verify-Account.Example.com/login?sid=123",
      },
      { include_page_hostname: true, consent_external_synthid: true },
    );

    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.data.page_hostname).toBe("verify-account.example.com");
      // SynthID external route is image-only and forced false for text.
      expect(result.data.consent_external_synthid).toBe(false);
    }
  });

  it("keeps FR8 external SynthID false for images unless explicitly opted in, and enforces single-use", () => {
    const fakePngB64 = Buffer.from("fake-png-bytes").toString("base64");
    const staged = ConsentDraft.stage({
      req_id: REQ_ID,
      session_id: SESSION_ID,
      modality: "image",
      payload: fakePngB64,
    });
    expect(staged.ok).toBe(true);
    if (!staged.ok) return;

    const initialPreview = staged.data.preview();
    expect(initialPreview.ok).toBe(true);
    if (initialPreview.ok) {
      expect(initialPreview.data.consent_external_synthid).toBe(false);
      expect(initialPreview.data.external_route_eligible).toBe(true);
    }

    const firstAuth = staged.data.authorize();
    expect(firstAuth.ok).toBe(true);
    if (firstAuth.ok) {
      expect(firstAuth.data.consent_external_synthid).toBe(false);
    }
    expect(staged.data.isConsumed()).toBe(true);

    // Replay of the same consent draft must fail cleanly without resending.
    const replayAuth = staged.data.authorize();
    expect(replayAuth.ok).toBe(false);
    if (!replayAuth.ok) {
      expect(replayAuth.error.code).toBe("consent_already_consumed");
    }
  });

  it("allows explicit FR8 SynthID opt-in for images and supports discard", () => {
    const fakePngB64 = Buffer.from("fake-png-bytes").toString("base64");
    const optedIn = buildConsentPayload(
      {
        req_id: REQ_ID,
        session_id: SESSION_ID,
        modality: "image",
        payload: fakePngB64,
      },
      { consent_external_synthid: true },
    );
    expect(optedIn.ok).toBe(true);
    if (optedIn.ok) {
      expect(optedIn.data.consent_external_synthid).toBe(true);
    }

    const toDiscard = ConsentDraft.stage({
      req_id: REQ_ID,
      session_id: SESSION_ID,
      modality: "image",
      payload: fakePngB64,
    });
    expect(toDiscard.ok).toBe(true);
    if (toDiscard.ok) {
      toDiscard.data.discard();
      expect(toDiscard.data.isConsumed()).toBe(true);
      expect(toDiscard.data.authorize().ok).toBe(false);
    }
  });
});
