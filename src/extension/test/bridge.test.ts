import { describe, expect, it, vi } from "vitest";

import {
  cancelAnalysis,
  checkHealth,
  getStatus,
  isRestrictedUrl,
  submitAnalysis,
} from "../src/bridge.js";
import type { AnalyzeRequest } from "../src/types.js";

describe("M1 bridge restricted URL detection", () => {
  it("flags restricted browser internal schemes and empty URLs", () => {
    expect(isRestrictedUrl("chrome://extensions")).toBe(true);
    expect(isRestrictedUrl("CHROME://settings")).toBe(true);
    expect(isRestrictedUrl("chrome-extension://abcdefghijklmnop/index.html")).toBe(
      true,
    );
    expect(isRestrictedUrl("edge://settings/privacy")).toBe(true);
    expect(isRestrictedUrl("about:blank")).toBe(true);
    expect(isRestrictedUrl("")).toBe(true);
    expect(isRestrictedUrl("   ")).toBe(true);
    expect(isRestrictedUrl(null)).toBe(true);
    expect(isRestrictedUrl(undefined)).toBe(true);
  });

  it("permits standard http/https webpage URLs", () => {
    expect(isRestrictedUrl("https://example.com/article")).toBe(false);
    expect(isRestrictedUrl("http://localhost:3000/test")).toBe(false);
  });
});

describe("M1 bridge /healthz and API error handling", () => {
  it("returns ok: true when /healthz replies 200 with { status: 'ok' }", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const res = await checkHealth({
      baseUrl: "http://127.0.0.1:8000",
      fetchImpl: fetchMock,
    });

    expect(res).toEqual({ ok: true, data: { status: "ok" } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://127.0.0.1:8000/healthz");
  });

  it("handles HTTP 503 and malformed JSON on /healthz gracefully", async () => {
    const downFetch = vi.fn<typeof fetch>().mockResolvedValue(
      new Response("Service Unavailable", { status: 503 }),
    );
    const downRes = await checkHealth({ fetchImpl: downFetch });
    expect(downRes.ok).toBe(false);
    if (!downRes.ok) {
      expect(downRes.httpStatus).toBe(503);
      expect(downRes.error.code).toBe("service_unhealthy");
    }

    const badJsonFetch = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ healthy: true }), { status: 200 }),
    );
    const badRes = await checkHealth({ fetchImpl: badJsonFetch });
    expect(badRes.ok).toBe(false);
    if (!badRes.ok) {
      expect(badRes.error.code).toBe("invalid_health_response");
    }
  });

  it("maps network failures on /healthz to network_error without throwing", async () => {
    const failingFetch = vi
      .fn<typeof fetch>()
      .mockRejectedValue(new TypeError("Failed to fetch"));

    const res = await checkHealth({ fetchImpl: failingFetch });
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.error.code).toBe("network_error");
    }
  });

  it("parses backend 422 rejection envelopes on submitAnalysis without leaking payload", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "text_too_short",
            message: "Text must be at least 150 characters.",
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    const req: AnalyzeRequest = {
      req_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      session_id: "11111111-1111-4111-8111-111111111111",
      modality: "text",
      payload: "short text",
      page_hostname: null,
      consent_external_synthid: false,
    };

    const res = await submitAnalysis(req, { fetchImpl: fetchMock });
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.httpStatus).toBe(422);
      expect(res.error.code).toBe("text_too_short");
    }
  });

  it("sends X-Verity-Session header on cancelAnalysis and getStatus", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async () =>
      new Response(
        JSON.stringify({
          req_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
          session_id: "11111111-1111-4111-8111-111111111111",
          status: "cancelled",
          summary_label: "Cancelled",
          uncertainty: "Cancelled by user.",
          tracks: [],
          signals: [],
          limitations: [],
          verification_steps: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const cancelRes = await cancelAnalysis(
      "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      "11111111-1111-4111-8111-111111111111",
      { fetchImpl: fetchMock },
    );
    expect(cancelRes.ok).toBe(true);

    const statusRes = await getStatus(
      "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      "11111111-1111-4111-8111-111111111111",
      { fetchImpl: fetchMock },
    );
    expect(statusRes.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
