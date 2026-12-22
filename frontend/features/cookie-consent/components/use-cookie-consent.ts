"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/features/auth";
import { unwrap, validatedGet, validatedPut } from "@/lib/core/http/api";
import {
  UserCookieConsentResponseSchema,
  type UserCookieConsentUpdate,
} from "@/lib/core/schemas";
import { useSessionHint } from "@/lib/session/use-session-hint";
import {
  COOKIE_CONSENT_OPEN_PREFERENCES_EVENT,
  COOKIE_CONSENT_VERSION,
  CookieConsentLevel,
  CookieConsentState,
  clearOptionalBrowserStorage,
  isCurrentCookieConsent,
  notifyCookieConsentUpdated,
  readCookieConsentFromBrowser,
  writeCookieConsent,
} from "../consent-storage";

type ConsentReconciliation =
  | { outcome: "adopt"; consent: CookieConsentState }
  | { outcome: "ask" }
  | { outcome: "keep" };

/**
 * `asking` is the prompt a signed-in account must answer. `preferences` is
 * the dialog somebody opened from a Cookie settings link, closable as it is.
 */
type ConsentDialogStatus = "loading" | "hidden" | "asking" | "preferences";

/**
 * Decide what the signed-in account's record means for the cookie already in
 * the browser. The jar is shared, so a second account inherits the first's
 * choice, which must not be recorded as `consent_source: "banner"`.
 */
async function reconcileConsentForAccount(
  userId: number,
  getChooser: () => number | null,
  syncConsentForUser: (
    userId: number,
    value: CookieConsentState,
  ) => Promise<void>,
  isCancelled: () => boolean,
): Promise<ConsentReconciliation> {
  const result = await validatedGet(
    UserCookieConsentResponseSchema.nullable(),
    "/settings/user/cookie-consent",
  );
  if (isCancelled()) {
    return { outcome: "keep" };
  }
  // A failed read is not evidence of anything, so a choice the browser holds
  // stands. Without one there is nothing to keep, and the account is asked.
  if (!result.success) {
    const held = readCookieConsentFromBrowser();
    return held && isCurrentCookieConsent(held)
      ? { outcome: "keep" }
      : { outcome: "ask" };
  }

  const stored = result.data;
  if (stored && stored.consent_version === COOKIE_CONSENT_VERSION) {
    // This account has decided before, so its record is the answer whatever
    // the browser is carrying. `writeCookieConsent` restamps the cookie's
    // timestamp; the true `consented_at` lives on the record.
    const adopted = writeCookieConsent(stored.consent_level);
    if (stored.consent_level !== "all") {
      clearOptionalBrowserStorage();
    }
    return { outcome: "adopt", consent: adopted };
  }

  // Nothing on record for this account -- either it has never answered, or
  // the policy version moved and its answer no longer covers it.
  const browserConsent = readCookieConsentFromBrowser();
  if (
    getChooser() === userId &&
    browserConsent &&
    isCurrentCookieConsent(browserConsent)
  ) {
    await syncConsentForUser(userId, browserConsent).catch(() => {
      // Best-effort persistence for authenticated user audit trail.
    });
    return { outcome: "keep" };
  }

  // Ask, rather than inherit. Nothing is written to this account's audit
  // trail until it answers, and the optional storage the previous consent
  // permitted is cleared in the meantime.
  clearOptionalBrowserStorage();
  return { outcome: "ask" };
}

/**
 * The consent decision itself: what the browser carries, what the signed-in
 * account has on record, and how a new answer is persisted. Owns no markup,
 * so the banner's interaction policy can change without touching any of it.
 */
export function useCookieConsent() {
  const { isAuthenticated, isLoading: isAuthLoading, user } = useAuth();
  const hasSessionHint = useSessionHint();
  // The same "signed in" `AuthGate` draws protected content on: the hint
  // outlives its session, and React state outlives a session torn down.
  const signedInUserId =
    isAuthenticated && !isAuthLoading && hasSessionHint
      ? (user?.id ?? null)
      : null;
  // Lifecycle only. `isSaving` stays its own flag because it is orthogonal:
  // the dialog can be closed and a PUT still in flight, and the footer link
  // can reopen it in that window -- which is what the guard below is for.
  const [status, setStatus] = useState<ConsentDialogStatus>("loading");
  const [consent, setConsent] = useState<CookieConsentState | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const lastSyncedKeyRef = useRef<string | null>(null);
  // The account that answered in this page session, `null` for a visitor. A
  // public page keeps this hook mounted across a sign-out, so a bare boolean
  // would write A's level into B's audit trail.
  const choiceOwnerRef = useRef<number | null>(null);

  const syncConsentForUser = useCallback(
    async (userId: number, value: CookieConsentState): Promise<void> => {
      const syncKey = `${userId}:${value.version}:${value.level}:${value.updatedAt}`;
      if (lastSyncedKeyRef.current === syncKey) {
        return;
      }

      unwrap(
        await validatedPut(
          UserCookieConsentResponseSchema,
          "/settings/user/cookie-consent",
          {
            consent_level: value.level,
            consent_version: value.version,
            consent_source: "banner",
          } satisfies UserCookieConsentUpdate,
        ),
      );
      lastSyncedKeyRef.current = syncKey;
    },
    [],
  );

  /* oxlint-disable react/set-state-in-effect -- Consent state initializes from the browser cookie after hydration. */
  useEffect(() => {
    const storedConsent = readCookieConsentFromBrowser();

    if (!storedConsent || !isCurrentCookieConsent(storedConsent)) {
      clearOptionalBrowserStorage();
      setConsent(null);
      notifyCookieConsentUpdated(null);
      // Nobody is asked here: a visitor gets only necessary storage, and an
      // account may have an answer on record. The reconcile below asks.
      setStatus("hidden");
      return;
    }

    setConsent(storedConsent);
    notifyCookieConsentUpdated(storedConsent);
    setStatus("hidden");
  }, []);
  /* oxlint-enable react/set-state-in-effect */

  useEffect(() => {
    // Only "hidden" may open: during "loading" the cookie has not been read
    // yet, and "asking" must not become closable.
    const openPreferences = () =>
      setStatus((current) => (current === "hidden" ? "preferences" : current));
    window.addEventListener(
      COOKIE_CONSENT_OPEN_PREFERENCES_EVENT,
      openPreferences,
    );

    return () => {
      window.removeEventListener(
        COOKIE_CONSENT_OPEN_PREFERENCES_EVENT,
        openPreferences,
      );
    };
  }, []);

  useEffect(() => {
    if (signedInUserId === null) {
      return;
    }

    const userId = signedInUserId;
    const cancellation = new AbortController();
    const isCancelled = () => cancellation.signal.aborted;

    const applyReconciliation = async () => {
      const reconciliation = await reconcileConsentForAccount(
        userId,
        () => choiceOwnerRef.current,
        syncConsentForUser,
        isCancelled,
      );
      if (isCancelled() || reconciliation.outcome === "keep") {
        return;
      }

      const next =
        reconciliation.outcome === "adopt" ? reconciliation.consent : null;
      setConsent(next);
      notifyCookieConsentUpdated(next);
      setStatus(next ? "hidden" : "asking");
    };

    void applyReconciliation();

    return () => {
      cancellation.abort();
      // The question was for this account. Whoever is here next is a visitor,
      // who is not asked, or an account whose own record is read first.
      setStatus((current) => (current === "asking" ? "hidden" : current));
    };
  }, [signedInUserId, syncConsentForUser]);

  const saveChoice = async (level: CookieConsentLevel) => {
    setIsSaving(true);

    try {
      const nextConsent = writeCookieConsent(level);
      choiceOwnerRef.current = signedInUserId;

      if (level !== "all") {
        clearOptionalBrowserStorage();
      }

      setConsent(nextConsent);
      notifyCookieConsentUpdated(nextConsent);
      setStatus("hidden");

      if (signedInUserId !== null) {
        // Deliberately best-effort: the browser already holds the choice, and
        // `lastSyncedKeyRef` stays unset, so the next sign-in reconcile
        // retries the audit write.
        await syncConsentForUser(signedInUserId, nextConsent).catch(() => {});
      }
    } finally {
      setIsSaving(false);
    }
  };

  return {
    status,
    consent,
    isSaving,
    /** A signed-in account has not answered, so it may not dismiss this. */
    isBlockingConsentDecision: status === "asking",
    saveChoice,
    hideDialog: () => setStatus("hidden"),
  };
}
