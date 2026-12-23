// @vitest-environment jsdom

import { act, cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthContextType } from "@/features/auth/types";
import { renderWithQueryClient } from "./support/render-support";

/**
 * Whose decision the banner is recording. A second account signing in on the
 * same browser inherited the first one's choice, written to its record as
 * `consent_source: "banner"`. These assert the account's own stored record.
 */

const { validatedGet, validatedPut, useAuth } = vi.hoisted(() => ({
  validatedGet: vi.fn<typeof import("@/lib/core/http/api").validatedGet>(),
  validatedPut: vi.fn<typeof import("@/lib/core/http/api").validatedPut>(),
  useAuth: vi.fn<typeof import("@/features/auth").useAuth>(),
}));

vi.mock("@/lib/core/http/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/core/http/api")>()),
  validatedGet,
  validatedPut,
}));

vi.mock("@/features/auth", () => ({ useAuth }));

import { CookieConsentManager } from "../features/cookie-consent/components/cookie-consent-manager";
import {
  COOKIE_CONSENT_COOKIE_NAME,
  COOKIE_CONSENT_VERSION,
  readCookieConsentFromBrowser,
  requestCookieConsentPreferences,
} from "../features/cookie-consent/consent-storage";
import {
  AUTH_STATE_COOKIE_NAME,
  AUTH_STATE_COOKIE_VALUE,
  clearAuthStateCookie,
} from "@/lib/session/auth-state-cookie";

/** The banner is the only element that is blocking, so its title identifies it. */
const BANNER_TITLE = "Cookie and Local Storage Preferences";

/** The whole context, because that is what `useAuth` answers with. */
function authState(user: AuthContextType["user"]): AuthContextType {
  return {
    user,
    isAuthenticated: user !== null,
    isLoading: false,
    login: async () => {},
    logout: async () => {},
    checkAuth: async () => {},
  };
}

/** Signed out on both halves: no user, and no session hint in the jar. */
function signedOut() {
  clearAuthStateCookie();
  useAuth.mockReturnValue(authState(null));
}

function signedInAs(id: number) {
  document.cookie = `${AUTH_STATE_COOKIE_NAME}=${AUTH_STATE_COOKIE_VALUE}; Path=/`;
  useAuth.mockReturnValue(
    authState({
      id,
      email: `account-${id}@example.test`,
      display_name: `Account ${id}`,
      is_active: true,
      is_admin: false,
      email_verified: true,
      email_verified_at: null,
      last_login: null,
      created_at: "2026-08-01T00:00:00Z",
      updated_at: "2026-08-01T00:00:00Z",
    }),
  );
}

/** A choice already in the jar, as though the previous account had accepted. */
function putConsentCookieInTheJar(level: "all" | "necessary") {
  document.cookie =
    `${COOKIE_CONSENT_COOKIE_NAME}=` +
    encodeURIComponent(
      `${COOKIE_CONSENT_VERSION}|${level}|2026-08-01T00:00:00.000Z`,
    ) +
    "; Path=/";
}

function serverAnswers(
  stored: {
    consent_level: "all" | "necessary";
    consent_version: string;
  } | null,
) {
  validatedGet.mockResolvedValue({
    success: true,
    data:
      stored === null
        ? null
        : {
            ...stored,
            consent_source: "banner",
            consented_at: "2026-07-01T00:00:00.000Z",
            updated_at: "2026-07-01T00:00:00.000Z",
          },
  });
}

/** Lets the mount effect read the cookie and the reconcile await its fetch. */
async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function mount() {
  const view = renderWithQueryClient(<CookieConsentManager />);
  await settle();
  return view;
}

beforeEach(() => {
  validatedGet.mockReset();
  validatedPut.mockReset();
  useAuth.mockReset();
  validatedPut.mockResolvedValue({
    success: true,
    data: {
      consent_level: "all",
      consent_version: COOKIE_CONSENT_VERSION,
      consent_source: "banner",
      consented_at: "2026-08-22T00:00:00.000Z",
      updated_at: "2026-08-22T00:00:00.000Z",
    },
  });
  document.cookie = `${COOKIE_CONSENT_COOKIE_NAME}=; Path=/; Max-Age=0`;
  clearAuthStateCookie();
});

afterEach(cleanup);

describe("who the consent banner asks", () => {
  it("never asks a visitor, and never reads a record for one", async () => {
    signedOut();

    await mount();

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(validatedGet).not.toHaveBeenCalled();
  });

  it("waits while the session is still being resolved", async () => {
    signedInAs(1);
    const resolved = useAuth();
    useAuth.mockReturnValue({ ...resolved, isLoading: true });
    serverAnswers(null);

    const { rerender } = await mount();
    expect(screen.queryByText(BANNER_TITLE)).toBeNull();

    useAuth.mockReturnValue(resolved);
    rerender(<CookieConsentManager />);
    await settle();
    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("does not take a user without a session hint for signed in", async () => {
    // What is left after the interceptor gives a session up: React still holds
    // the user, and `AuthGate` is already taking the page down.
    signedInAs(1);
    clearAuthStateCookie();
    serverAnswers(null);

    await mount();

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(validatedGet).not.toHaveBeenCalled();
  });

  it("stays shut until the account's record has been read", async () => {
    // Opening first and closing on the answer is the flash: an account that
    // has decided, on a browser without the cookie, saw the banner blink.
    signedInAs(1);
    let answer: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      answer = resolve;
    });
    serverAnswers({
      consent_level: "all",
      consent_version: COOKIE_CONSENT_VERSION,
    });
    const stored = await validatedGet.getMockImplementation()!(
      expect.anything(),
      "",
    );
    validatedGet.mockImplementation(async () => {
      await gate;
      return stored;
    });

    await mount();
    expect(validatedGet).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(BANNER_TITLE)).toBeNull();

    answer();
    await settle();
    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(readCookieConsentFromBrowser()?.level).toBe("all");
  });

  it("does not let an asked account leave without an answer", async () => {
    const user = userEvent.setup();
    signedInAs(1);
    serverAnswers(null);
    await mount();

    await user.keyboard("{Escape}");
    requestCookieConsentPreferences();
    await user.keyboard("{Escape}");

    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("asks when the record cannot be read and the browser holds no answer", async () => {
    signedInAs(1);
    validatedGet.mockResolvedValue({
      success: false,
      error: { status: 503, message: "unavailable", kind: "service" },
    });

    await mount();

    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("takes the question away with the session it was put to", async () => {
    signedInAs(1);
    serverAnswers(null);
    await mount();
    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();

    // The interceptor's teardown: the hint goes, the user object stays.
    await act(async () => {
      clearAuthStateCookie();
    });

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
  });

  it("opens for a visitor who asks, and lets them close it unanswered", async () => {
    const user = userEvent.setup();
    signedOut();
    await mount();

    act(() => requestCookieConsentPreferences());
    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();

    await user.keyboard("{Escape}");
    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(readCookieConsentFromBrowser()).toBeNull();
  });
});

describe("the consent banner when the signed-in account changes", () => {
  it("asks an account that has never answered, rather than inheriting the jar", async () => {
    // The defect, stated as a test: account B arrives on a browser where A
    // accepted everything.
    putConsentCookieInTheJar("all");
    signedInAs(2);
    serverAnswers(null);

    await mount();

    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("writes nothing to the audit trail of an account that has not answered", async () => {
    // The half that matters legally. Inheriting quietly would be bad; writing
    // `consent_source: "banner"` for a banner this account never saw is a
    // false record of consent.
    putConsentCookieInTheJar("all");
    signedInAs(2);
    serverAnswers(null);

    await mount();

    expect(validatedPut).not.toHaveBeenCalled();
    // Asked rather than inherited: the banner offers the two choices and no
    // "Keep current", which would hand this account the previous one's answer.
    expect(screen.getByRole("button", { name: "Accept all" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Keep current" })).toBeNull();
  });

  it("lets an account's own stored record overrule the jar", async () => {
    // Not merely "does not inherit": B chose `necessary` on another device,
    // and that must survive arriving on a browser whose cookie says `all`.
    putConsentCookieInTheJar("all");
    signedInAs(2);
    serverAnswers({
      consent_level: "necessary",
      consent_version: COOKIE_CONSENT_VERSION,
    });

    await mount();

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(readCookieConsentFromBrowser()?.level).toBe("necessary");
  });

  it("leaves an account that has answered alone", async () => {
    // The positive control, and the one that makes the first two mean
    // something: prompting on every sign-in would pass those tests too, and
    // would re-ask everybody who has already decided.
    putConsentCookieInTheJar("all");
    signedInAs(1);
    serverAnswers({
      consent_level: "all",
      consent_version: COOKIE_CONSENT_VERSION,
    });

    await mount();

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(readCookieConsentFromBrowser()?.level).toBe("all");
  });

  it("asks an account whose browser a visitor answered on", async () => {
    // The visitor chose for the browser. Nothing says the account signing in
    // next is the same person, so its audit trail records only its own answer.
    signedOut();
    serverAnswers(null);
    const { rerender } = await mount();
    act(() => requestCookieConsentPreferences());
    await act(async () => {
      screen.getByRole("button", { name: "Accept all" }).click();
      await Promise.resolve();
    });

    signedInAs(5);
    rerender(<CookieConsentManager />);
    await settle();

    expect(validatedPut).not.toHaveBeenCalled();
    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("does not carry one account's choice through a sign-out into the next", async () => {
    // A public page keeps this mounted across a sign-out, so a ref recording
    // only *that* a choice was made would still be set for the next account.
    signedInAs(4);
    serverAnswers(null);
    const { rerender } = await mount();

    await act(async () => {
      screen.getByRole("button", { name: "Accept all" }).click();
      await Promise.resolve();
    });
    validatedPut.mockClear();

    // Signed out, then in as somebody else -- no remount in between.
    signedOut();
    await act(async () => {
      rerender(<CookieConsentManager />);
      await Promise.resolve();
    });
    signedInAs(6);
    await act(async () => {
      rerender(<CookieConsentManager />);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(validatedPut).not.toHaveBeenCalled();
    expect(screen.getByText(BANNER_TITLE)).toBeTruthy();
  });

  it("keeps the browser's answer when the record cannot be read", async () => {
    // A failed request is not evidence that nobody consented. Treating it as
    // one would re-ask a signed-in viewer every time the backend hiccups.
    putConsentCookieInTheJar("all");
    signedInAs(1);
    validatedGet.mockResolvedValue({
      success: false,
      error: { status: 503, message: "unavailable", kind: "service" },
    });

    await mount();

    expect(screen.queryByText(BANNER_TITLE)).toBeNull();
    expect(validatedPut).not.toHaveBeenCalled();
  });
});
