export const RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT =
  "riot-credential-health-updated";

let sharedChannel: BroadcastChannel | null = null;

/**
 * One channel per tab: a channel never hears its own posts, so the tab that
 * notifies refreshes from the window event alone and not twice.
 */
function otherTabs(): BroadcastChannel | null {
  if (typeof BroadcastChannel === "undefined") {
    return null;
  }
  sharedChannel ??= new BroadcastChannel(RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT);
  return sharedChannel;
}

/**
 * Ask mounted queries to reload the backend-owned credential-health state, in
 * this tab and in every other open tab of the browser.
 */
export function notifyRiotCredentialHealthUpdated() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT));
    otherTabs()?.postMessage(null);
  }
}

/** Run `onUpdated` for a notification from any tab. Returns the unsubscribe. */
export function subscribeToRiotCredentialHealth(
  onUpdated: () => void,
): () => void {
  const channel = otherTabs();
  window.addEventListener(RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT, onUpdated);
  channel?.addEventListener("message", onUpdated);
  return () => {
    window.removeEventListener(RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT, onUpdated);
    channel?.removeEventListener("message", onUpdated);
  };
}
