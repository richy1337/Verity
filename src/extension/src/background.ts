/**
 * Verity MV3 background service worker.
 *
 * Registers user-triggered context menu entries and opens the extension-owned
 * Side Panel. Never runs passive page scanners or background DOM capture.
 */

import { isRestrictedUrl } from "./bridge.js";

export const MENU_INSPECT_TEXT = "verity-inspect-text";
export const MENU_INSPECT_IMAGE = "verity-inspect-image";

function registerContextMenus(): void {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: MENU_INSPECT_TEXT,
      title: "Inspect selected text with Verity",
      contexts: ["selection"],
    });
    chrome.contextMenus.create({
      id: MENU_INSPECT_IMAGE,
      title: "Inspect image with Verity",
      contexts: ["image"],
    });
  });
}

async function openSidePanelForTab(tab?: chrome.tabs.Tab): Promise<void> {
  if (!chrome.sidePanel?.open) {
    return;
  }
  if (tab?.windowId !== undefined) {
    await chrome.sidePanel.open({ windowId: tab.windowId });
  }
}

chrome.runtime.onInstalled.addListener(() => {
  registerContextMenus();
});

chrome.action.onClicked.addListener((tab) => {
  void openSidePanelForTab(tab);
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  void openSidePanelForTab(tab);

  if (isRestrictedUrl(tab?.url)) {
    // TODO(#110): Notify Side Panel with structured restricted_url rejection reason.
    return;
  }

  if (info.menuItemId === MENU_INSPECT_TEXT) {
    // TODO(#110): Capture active-tab text selection (via info.selectionText or on-demand
    // chrome.scripting.executeScript running content.js) and hand off staged text +
    // optional hostname to Side Panel via ephemeral runtime messaging.
    return;
  }

  if (info.menuItemId === MENU_INSPECT_IMAGE) {
    // TODO(#110): Fetch selected static image bytes from info.srcUrl within activeTab scope,
    // check MAX_IMAGE_SIZE, and hand off staged image preview to Side Panel.
  }
});
