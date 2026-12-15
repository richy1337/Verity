/**
 * On-demand selection reader stub.
 *
 * IMPORTANT: Never register this file under `content_scripts` in manifest.json.
 * It is only injected explicitly on user gesture via chrome.scripting.executeScript
 * within `activeTab` scope (FR1, FR9, H4).
 */

export interface CapturedSelection {
  text: string;
  pageHostname: string;
}

/**
 * Reads the user's current DOM text selection without mutating the page.
 *
 * TODO(#110): Return structured selection metadata (including optional bare
 * hostname for Fraud Option A) to background.ts when invoked on demand.
 */
export function readSelectedText(
  win: Pick<Window, "getSelection"> = window,
): string | null {
  const selected = win.getSelection?.()?.toString();
  if (!selected || selected.trim().length === 0) {
    return null;
  }
  return selected;
}

export function captureSelectionStub(): CapturedSelection | null {
  const text = readSelectedText();
  if (!text) {
    return null;
  }
  return {
    text,
    pageHostname: window.location.hostname,
  };
}

// Guarded on-demand message responder used when injected via chrome.scripting.executeScript.
// TODO(#110): Replace with full typed selection/image capture protocol with background.ts.
if (typeof chrome !== "undefined" && chrome.runtime?.onMessage) {
  chrome.runtime.onMessage.addListener(
    (
      message: { type?: string } | undefined,
      _sender: chrome.runtime.MessageSender,
      sendResponse: (response: CapturedSelection | null) => void,
    ) => {
      if (message?.type === "verity:read-selection") {
        sendResponse(captureSelectionStub());
      }
    },
  );
}
