import { useSyncExternalStore } from "react";

import {
  hasAuthStateCookie,
  subscribeToAuthStateCookie,
} from "./auth-state-cookie";

/**
 * Whether the browser carries the session hint, as render state. Subscribed
 * rather than read during render: the cookie changes without any React state
 * changing. Not in `auth-state-cookie.ts`, which `proxy.ts` imports.
 */
export function useSessionHint(): boolean {
  return useSyncExternalStore(
    subscribeToAuthStateCookie,
    hasAuthStateCookie,
    () => false,
  );
}
