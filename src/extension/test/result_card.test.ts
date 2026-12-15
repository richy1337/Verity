import { describe, expect, it } from "vitest";

import { LIMIT_NO_GUARANTEE } from "../src/constants.js";
import {
  accept,
  cancel,
  createInitialCardState,
  reject,
  start,
} from "../src/result_card.js";
import type { AnalyzeResponse, RequestKey } from "../src/types.js";

const KEY_A: RequestKey = {
  req_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  session_id: "11111111-1111-4111-8111-111111111111",
};

const KEY_B: RequestKey = {
  req_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  session_id: "11111111-1111-4111-8111-111111111111",
};

const KEY_OTHER_SESSION: RequestKey = {
  req_id: KEY_A.req_id,
  session_id: "99999999-9999-4999-8999-999999999999",
};

function makeValidCompletedResponse(key: RequestKey): AnalyzeResponse {
  return {
    req_id: key.req_id,
    session_id: key.session_id,
    status: "completed",
    summary_label: "Signals lean toward AI-assisted text",
    uncertainty: "Moderate uncertainty; short edits can shift scores.",
    tracks: [
      {
        track: "ai_text",
        status: "completed",
        direction: "higher",
        summary_label: "Higher AI-text signal",
        calibrated_score: 0.78,
        uncertainty: "Moderate calibration interval.",
        false_positive_warning:
          "Authentic human-written text can still trigger higher signals.",
        signals: [
          {
            signal_id: "text.burstiness",
            source: "observed_signal",
            locator: "chars 0-300",
            summary: "Low sentence-length variation observed.",
          },
        ],
        limitations: [LIMIT_NO_GUARANTEE],
        verification_steps: ["Verify directly with the author or source."],
      },
    ],
    signals: [
      {
        signal_id: "text.vocabulary_diversity",
        source: "observed_signal",
        locator: "chars 0-300",
        summary: "0.52 of words are distinct.",
      },
    ],
    limitations: [LIMIT_NO_GUARANTEE],
    verification_steps: ["Check the original source before relying on this."],
  };
}

describe("M3 Result Card state machine (INV1-INV3)", () => {
  it("transitions idle -> pending -> completed for matching req_id and session_id", () => {
    const initial = createInitialCardState();
    const started = start(initial, KEY_A);
    expect(started.accepted).toBe(true);
    expect(started.state.status).toBe("pending");
    expect(started.state.response).toBeNull();

    const reply = makeValidCompletedResponse(KEY_A);
    const finished = accept(started.state, reply);
    expect(finished.accepted).toBe(true);
    expect(finished.state.status).toBe("completed");
    expect(finished.state.response).toEqual(reply);
  });

  it("drops stale or mismatched req_id / session_id replies (INV3)", () => {
    const started = start(createInitialCardState(), KEY_B).state;

    // Reply for old req_id (KEY_A) while KEY_B is active -> dropped
    const staleReq = accept(started, makeValidCompletedResponse(KEY_A));
    expect(staleReq.accepted).toBe(false);
    expect(staleReq.reason).toBe("mismatched_key");
    expect(staleReq.state.status).toBe("pending");
    expect(staleReq.state.response).toBeNull();

    // Reply with matching req_id but wrong session_id -> dropped
    const startedA = start(createInitialCardState(), KEY_A).state;
    const wrongSession = accept(
      startedA,
      makeValidCompletedResponse(KEY_OTHER_SESSION),
    );
    expect(wrongSession.accepted).toBe(false);
    expect(wrongSession.reason).toBe("mismatched_key");
    expect(wrongSession.state.status).toBe("pending");

    // Reply with missing session_id -> dropped
    const missingSession = accept(startedA, {
      ...makeValidCompletedResponse(KEY_A),
      session_id: null,
    });
    expect(missingSession.accepted).toBe(false);
    expect(missingSession.reason).toBe("mismatched_key");
  });

  it("suppresses late replies after local cancellation (INV3 / FR11)", () => {
    const started = start(createInitialCardState(), KEY_A).state;
    const cancelled = cancel(started, KEY_A);
    expect(cancelled.accepted).toBe(true);
    expect(cancelled.state.status).toBe("cancelled");
    expect(cancelled.state.response).toBeNull();

    // Late completed response for the cancelled key must be dropped
    const late = accept(cancelled.state, makeValidCompletedResponse(KEY_A));
    expect(late.accepted).toBe(false);
    expect(late.reason).toBe("already_cancelled");
    expect(late.state.status).toBe("cancelled");
    expect(late.state.response).toBeNull();
  });

  it("clears previous evidence when starting a new check", () => {
    const startedA = start(createInitialCardState(), KEY_A).state;
    const completedA = accept(
      startedA,
      makeValidCompletedResponse(KEY_A),
    ).state;
    expect(completedA.response).not.toBeNull();

    const startedB = start(completedA, KEY_B).state;
    expect(startedB.status).toBe("pending");
    expect(startedB.activeKey).toEqual(KEY_B);
    expect(startedB.response).toBeNull();
    expect(startedB.rejection).toBeNull();
  });

  it("coerces malformed completed responses to local failed with no verdict (INV2 / MIS M3)", () => {
    const started = start(createInitialCardState(), KEY_A).state;

    // Completed response missing signals and limitations
    const malformed: AnalyzeResponse = {
      req_id: KEY_A.req_id,
      session_id: KEY_A.session_id,
      status: "completed",
      summary_label: "Looks safe",
      uncertainty: "None",
      tracks: [],
      signals: [],
      limitations: [],
      verification_steps: [],
    };

    const result = accept(started, malformed);
    expect(result.accepted).toBe(true);
    expect(result.reason).toBe("malformed_completed_coerced_to_failed");
    expect(result.state.status).toBe("failed");
    expect(result.state.response?.status).toBe("failed");
    expect(result.state.response?.signals).toEqual([]);
    expect(result.state.response?.limitations).toContain(LIMIT_NO_GUARANTEE);
  });

  it("handles pre-admission reject separately from service verdicts and ignores mismatched keys", () => {
    const started = start(createInitialCardState(), KEY_A).state;

    const ignored = reject(started, KEY_B, {
      code: "text_too_short",
      message: "Too short",
    });
    expect(ignored.accepted).toBe(false);
    expect(ignored.state.status).toBe("pending");

    const rejected = reject(started, KEY_A, {
      code: "text_too_short",
      message: "Selected text must be at least 150 characters.",
    });
    expect(rejected.accepted).toBe(true);
    expect(rejected.state.status).toBe("rejected");
    expect(rejected.state.response).toBeNull();
    expect(rejected.state.rejection?.code).toBe("text_too_short");
  });
});
