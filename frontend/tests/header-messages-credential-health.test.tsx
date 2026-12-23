// @vitest-environment jsdom

import { cleanup, screen, waitFor } from "@testing-library/react";

import { renderWithQueryClient } from "./support/render-support";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  isAdmin: true,
  serviceStatus: {
    is_under_maintenance: true,
    reason: "api_key_invalid",
    credential_status: "invalid",
    health_revision: 7,
    observed_at: "2026-08-11T20:00:00Z",
    has_recent_recovery: false,
    recovery_notice_key: null,
  },
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/players",
}));

vi.mock("@/features/auth", () => ({
  useAuth: () => ({
    user: { id: 9, is_admin: state.isAdmin },
    isAuthenticated: true,
    isLoading: false,
  }),
}));

// Spread, not a literal: a factory listing exports by hand drops every one
// the module gains, and the reader that needed a storage key was throwing
// inside a `try` that answered with the empty default.
vi.mock("@/features/cookie-consent", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/cookie-consent")>()),
  COOKIE_CONSENT_UPDATED_EVENT: "cookie-consent-updated",
  canUseOptionalStorage: () => false,
}));

vi.mock("@/lib/core/http/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/core/http/api")>()),
  validatedGet: vi
    .fn<typeof import("@/lib/core/http/api").validatedGet>()
    .mockImplementation(async () => ({
      success: true,
      data: state.serviceStatus,
    })),
}));

import { HeaderMessages } from "@/components/header-messages";
import { RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT } from "@/lib/core/riot/riot-credential-health-events";

function renderHeader() {
  renderWithQueryClient(
    <HeaderMessages />,
  );
}

describe("HeaderMessages credential health", () => {
  beforeEach(() => {
    state.isAdmin = true;
    state.serviceStatus.credential_status = "invalid";
  });

  it.each([
    ["invalid", /Riot API Key is invalid or expired/],
    ["missing", /No active Riot API Key is configured/],
  ])(
    "links an admin from the %s banner to the page that fixes it",
    async (status, copy) => {
      state.serviceStatus.credential_status = status;
      renderHeader();

      expect(await screen.findByText(copy)).toBeTruthy();
      expect(
        screen.getByRole("link", { name: "settings" }).getAttribute("href"),
      ).toBe("/settings");
    },
  );

  it("drops the banner when another tab reports a saved key", async () => {
    // The 15 s poll would get there too, long after the admin has decided
    // that the save did not work.
    renderHeader();
    expect(await screen.findByText(/Riot API Key is invalid or expired/)).toBeTruthy();

    // A new object: the query cache keeps the old one when it is only mutated.
    state.serviceStatus = {
      ...state.serviceStatus,
      credential_status: "valid",
    };
    const otherTab = new BroadcastChannel(RIOT_CREDENTIAL_HEALTH_UPDATED_EVENT);
    otherTab.postMessage(null);

    await waitFor(() =>
      expect(screen.queryByText(/Riot API Key is invalid or expired/)).toBeNull(),
    );
    otherTab.close();
  });

  it("projects the same invalid backend state for admin and non-admin users", async () => {
    renderHeader();
    expect(await screen.findByText(/Riot API Key is invalid or expired/)).toBeTruthy();

    cleanup();
    state.isAdmin = false;
    renderHeader();
    expect(await screen.findByText(/Application is under maintenance/)).toBeTruthy();
  });

  it("restores an invalid warning from server state after a remount", async () => {
    renderHeader();
    expect(await screen.findByText(/Riot API Key is invalid or expired/)).toBeTruthy();

    cleanup();
    renderHeader();
    expect(await screen.findByText(/Riot API Key is invalid or expired/)).toBeTruthy();
  });
});
