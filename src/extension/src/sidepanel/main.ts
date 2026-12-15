/**
 * Verity Side Panel shell entry point.
 *
 * Renders live /healthz status, default-off consent controls (Fraud Option A
 * hostname + FR8 SynthID), Result Card mount wired to M3 state machine, and
 * mandatory non-guarantee + image provenance disclosures. All text is treated
 * as inert (textContent only, never innerHTML).
 */

import { cancelAnalysis, checkHealth } from "../bridge.js";
import { defaultConsentOptions } from "../consent.js";
import {
  IMAGE_PROVENANCE_DISCLOSURE,
  LIMIT_NO_GUARANTEE,
  SYNTHID_MANUAL_URL,
} from "../constants.js";
import { cancel, createInitialCardState } from "../result_card.js";
import type { CardViewState } from "../types.js";

let cardState: CardViewState = createInitialCardState();

function getElement<T extends HTMLElement>(id: string): T | null {
  return document.getElementById(id) as T | null;
}

function renderDisclosures(): void {
  const limitEl = getElement<HTMLParagraphElement>("limit-no-guarantee");
  const provenanceEl = getElement<HTMLParagraphElement>(
    "image-provenance-disclosure",
  );
  const manualLinkEl = getElement<HTMLAnchorElement>("synthid-manual-link");

  if (limitEl) {
    limitEl.textContent = LIMIT_NO_GUARANTEE;
  }
  if (provenanceEl) {
    provenanceEl.textContent = IMAGE_PROVENANCE_DISCLOSURE;
  }
  if (manualLinkEl) {
    manualLinkEl.href = SYNTHID_MANUAL_URL;
  }
}

function renderDefaultConsentCheckboxes(): void {
  const defaults = defaultConsentOptions();
  const hostnameCheckbox = getElement<HTMLInputElement>("opt-hostname");
  const synthidCheckbox = getElement<HTMLInputElement>("opt-synthid");

  if (hostnameCheckbox) {
    hostnameCheckbox.checked = defaults.include_page_hostname;
  }
  if (synthidCheckbox) {
    synthidCheckbox.checked = defaults.consent_external_synthid;
  }
}

/**
 * Renders current M3 CardViewState into the Result Card mount using inert text.
 *
 * TODO(#111): Render structured TrackAssessment cards, source-tagged Signal chips
 * ("Observed Input Signal", "External Reference", "Model Inference"), and
 * false-positive warnings.
 * TODO(#112): Add keyboard shortcut handling and full ARIA accessibility polish.
 */
function renderCardState(state: CardViewState): void {
  const pillEl = getElement<HTMLSpanElement>("card-status-pill");
  const summaryEl = getElement<HTMLParagraphElement>("result-summary");
  const uncertaintyEl = getElement<HTMLParagraphElement>("result-uncertainty");
  const cancelBtn = getElement<HTMLButtonElement>("cancel-btn");

  if (pillEl) {
    pillEl.textContent = state.status;
    pillEl.className = `status-pill status-${state.status}`;
  }

  if (cancelBtn) {
    cancelBtn.disabled = state.status !== "pending";
  }

  if (!summaryEl || !uncertaintyEl) {
    return;
  }

  if (state.status === "idle") {
    summaryEl.textContent =
      "No active check yet. Select content on a webpage to inspect source-grounded signals and uncertainty.";
    uncertaintyEl.textContent = "";
    return;
  }

  if (state.status === "pending") {
    summaryEl.textContent = "Checking selection…";
    uncertaintyEl.textContent =
      "No assessment is available until analysis completes.";
    return;
  }

  if (state.status === "cancelled") {
    summaryEl.textContent = "Check cancelled.";
    uncertaintyEl.textContent =
      "No assessment was produced and any late replies will be ignored.";
    return;
  }

  if (state.status === "rejected" && state.rejection) {
    summaryEl.textContent = "Selection could not be submitted.";
    uncertaintyEl.textContent = state.rejection.message;
    return;
  }

  if (state.response) {
    summaryEl.textContent = state.response.summary_label;
    uncertaintyEl.textContent = state.response.uncertainty;
  }
}

async function refreshHealthStatus(): Promise<void> {
  const badgeEl = getElement<HTMLDivElement>("health-badge");
  const textEl = getElement<HTMLSpanElement>("health-text");
  if (!badgeEl || !textEl) {
    return;
  }

  badgeEl.className = "health-badge health-checking";
  textEl.textContent = "Checking local service…";

  const result = await checkHealth();
  if (result.ok) {
    badgeEl.className = "health-badge health-ok";
    textEl.textContent = `Local service connected (${result.data.status})`;
  } else {
    badgeEl.className = "health-badge health-error";
    textEl.textContent = "Local service offline";
  }
}

function wireControls(): void {
  const retryBtn = getElement<HTMLButtonElement>("health-retry-btn");
  retryBtn?.addEventListener("click", () => {
    void refreshHealthStatus();
  });

  const cancelBtn = getElement<HTMLButtonElement>("cancel-btn");
  cancelBtn?.addEventListener("click", () => {
    if (!cardState.activeKey) {
      return;
    }
    const key = cardState.activeKey;
    const transitioned = cancel(cardState, key);
    if (transitioned.accepted) {
      cardState = transitioned.state;
      renderCardState(cardState);
      void cancelAnalysis(key.req_id, key.session_id);
    }
  });

  // TODO(#110): Listen for staged selection messages from background.ts,
  // update preview, enable #analyze-btn, and invoke ConsentDraft + submitAnalysis.
}

function initSidePanel(): void {
  renderDisclosures();
  renderDefaultConsentCheckboxes();
  renderCardState(cardState);
  wireControls();
  void refreshHealthStatus();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initSidePanel);
} else {
  initSidePanel();
}
