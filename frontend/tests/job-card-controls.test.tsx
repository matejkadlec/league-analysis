// @vitest-environment jsdom

import { act, waitFor } from "@testing-library/react";
import { renderHookWithQueryClient } from "./support/render-support";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { validatedPost, toast } = vi.hoisted(() => ({
  validatedPost: vi.fn<typeof import("@/lib/core/http/api").validatedPost>(),
  toast: vi.fn<typeof import("@/lib/core/hooks").appToast.toast>(),
}));

vi.mock("@/lib/core/http/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/core/http/api")>()),
  validatedPost,
}));

vi.mock("@/lib/core/hooks", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/core/hooks")>()),
  useToast: () => ({ toast }),
}));

import { useJobCardControls } from "@/features/jobs/components/use-job-card-controls";
import type { ApiResponse } from "@/lib/core/http/api";
import type { JobConfiguration, JobExecution } from "@/lib/core/schemas";

const JOB: JobConfiguration = {
  id: 7,
  job_type: "MATCH_FETCHER",
  name: "Match Fetcher",
  description: null,
  schedule: "900",
  interval_seconds: 900,
  is_active: true,
  is_paused: false,
  is_running: false,
  is_stopping: false,
  is_force_stopping: false,
  is_test_running: false,
  is_test_paused: false,
  is_test_stopping: false,
  is_test_force_stopping: false,
  config_json: null,
  created_at: "2026-08-01T00:00:00Z",
  updated_at: "2026-08-01T00:00:00Z",
};

function execution(overrides: Partial<JobExecution> = {}): JobExecution {
  return {
    id: 100,
    job_config_id: 7,
    started_at: "2026-08-19T10:00:00Z",
    completed_at: null,
    status: "SUCCESS",
    api_requests_made: 0,
    records_created: 0,
    records_updated: 0,
    error_message: null,
    execution_log: null,
    detailed_logs: null,
    triggered_by: "user",
    has_api_key_error: false,
    execution_type: "REGULAR",
    ...overrides,
  };
}

/** The path of every request the hook made, in order. */
function requestedPaths() {
  return validatedPost.mock.calls.map((call) => call[1] as string);
}

function renderControls(
  job: Partial<JobConfiguration> = {},
  lastExecutionId: number | null = null,
  recentExecutions: JobExecution[] = [],
) {
  return renderHookWithQueryClient(() =>
    useJobCardControls({ ...JOB, ...job }, lastExecutionId, recentExecutions),
  );
}

beforeEach(() => {
  validatedPost.mockReset();
  validatedPost.mockResolvedValue({
    success: true,
    data: {
      success: true,
      message: "ok",
      is_running: false,
      is_paused: false,
      is_stopping: false,
      is_force_stopping: false,
    },
  });
  toast.mockReset();
});


describe("the one button that does five different things", () => {
  // `handleMainAction` is a cascade over four booleans, and the button is a
  // single icon on an admin page that controls the live scheduler. Every arm
  // sends a different request, and several of them are irreversible.

  it("triggers a run when the job is idle", async () => {
    const { result } = renderControls();

    act(() => result.current.handleMainAction());

    await waitFor(() => expect(requestedPaths()).toEqual(["/jobs/7/trigger"]));
  });

  it("asks a running job to stop, without forcing it", async () => {
    // `force` is the argument, not a separate endpoint, so the difference
    // between a graceful stop and a kill is one boolean at one call site.
    const { result } = renderControls({ is_running: true });

    act(() => result.current.handleMainAction());

    await waitFor(() => {
      expect(requestedPaths()).toEqual(["/jobs/7/stop"]);
      // No `force=false` either: the bag is empty unless the force is asked
      // for, so axios sends no query string at all.
      expect(validatedPost.mock.calls[0]?.[3]?.params).toEqual({});
    });
  });

  it("forces the stop only once a graceful stop is already in flight", async () => {
    // `stopMutation.mutate(isAnyStopping)` is what makes the force the second
    // press: pass `true` and one click kills a healthy job mid-write; pass
    // `false` and a job wedged in its stopping state can never be forced.
    const { result } = renderControls({ is_running: true, is_stopping: true });

    act(() => result.current.handleMainAction());

    await waitFor(() => {
      expect(requestedPaths()).toEqual(["/jobs/7/stop"]);
      // The flag rides in validatedPost's params argument now, so the force
      // stays observable one level up from the URL.
      expect(validatedPost.mock.calls[0]?.[3]?.params).toEqual({ force: true });
    });
  });

  it("stops the test run rather than the scheduled job when a test is running", async () => {
    // Both can be true at once, and the test branch is checked first for a
    // reason: hitting the regular endpoint here stops production work the
    // admin never touched, and leaves the test running.
    const { result } = renderControls({
      is_running: true,
      is_test_running: true,
    });

    act(() => result.current.handleMainAction());

    await waitFor(() =>
      expect(requestedPaths()).toEqual(["/jobs/7/test/stop"]),
    );
  });

  it.each([
    ["the scheduled job", { is_running: true, is_paused: true }, "/jobs/7/resume"],
    [
      // The test run resumes on its own flag; the scheduled run's is_paused
      // must not be what routes a click to /test/resume.
      "the test run",
      { is_test_running: true, is_test_paused: true },
      "/jobs/7/test/resume",
    ],
  ])("resumes %s when it is paused", async (_label, flags, path) => {
    const { result } = renderControls(flags);

    act(() => result.current.handleMainAction());

    await waitFor(() => expect(requestedPaths()).toEqual([path]));
  });

  it("sees a paused test run even while the scheduled job reports unpaused", async () => {
    // Pause is per run: `is_paused` belongs to the scheduled run and
    // `is_test_paused` to the test run. Deriving the card's paused state from
    // `is_paused` alone leaves a paused test run looking active.
    const { result } = renderControls({
      is_test_running: true,
      is_test_paused: true,
    });

    act(() => result.current.handleMainAction());

    await waitFor(() =>
      expect(requestedPaths()).toEqual(["/jobs/7/test/resume"]),
    );
  });

  // handleMainAction's paused branch delegates to handlePauseResume, so these
  // cases and the main-action resume cases above pin that one shared path
  // still reaches from each button.
  it.each([
    ["pauses", "the scheduled job", { is_running: true }, "/jobs/7/pause"],
    [
      "pauses",
      "the test run",
      { is_running: true, is_test_running: true },
      "/jobs/7/test/pause",
    ],
    [
      "resumes",
      "the scheduled job",
      { is_running: true, is_paused: true },
      "/jobs/7/resume",
    ],
    [
      "resumes",
      "the test run",
      { is_test_running: true, is_test_paused: true },
      "/jobs/7/test/resume",
    ],
    [
      // A paused scheduled run stays reachable while an unpaused test run
      // is live — routing by isTestRunning alone sent this to /test/resume
      // and left the scheduled run parked behind every test run.
      "resumes",
      "the paused scheduled run behind a live test run",
      { is_running: true, is_paused: true, is_test_running: true },
      "/jobs/7/resume",
    ],
  ])("%s %s from the pause control", async (_verb, _label, flags, path) => {
    const { result } = renderControls(flags);

    act(() => result.current.handlePauseResume());

    await waitFor(() => expect(requestedPaths()).toEqual([path]));
  });

  // Each control has three endings and only success changes the card, because
  // the job flags come from a refetch. On either failure the card is unchanged,
  // so the toast is the only thing that says the press did nothing.
  const FAILURES: [string, ApiResponse<unknown>][] = [
    [
      "refused by the server",
      {
        success: true,
        data: {
          success: false,
          message: "no",
          is_running: true,
          is_paused: false,
          is_stopping: false,
          is_force_stopping: false,
        },
      },
    ],
    [
      "never delivered",
      {
        success: false,
        error: {
          status: 500,
          kind: "service",
          message: "The service is unavailable.",
        },
      },
    ],
  ];

  it.each(FAILURES)(
    "says so when a pause is %s rather than leaving the card unchanged in silence",
    async (_label, response) => {
      validatedPost.mockResolvedValue(response);
      const { result } = renderControls({ is_running: true });

      act(() => result.current.handlePauseResume());

      await waitFor(() => expect(toast).toHaveBeenCalled());
      const [call] = toast.mock.calls.at(-1) as [
        { title: string; variant: string },
      ];
      expect(call.title).toContain("could not be paused");
      expect(call.variant).toBe("error");
    },
  );

  it.each(FAILURES)(
    "says so when a stop is %s rather than leaving the card unchanged in silence",
    async (_label, response) => {
      validatedPost.mockResolvedValue(response);
      const { result } = renderControls({ is_running: true });

      act(() => result.current.handleMainAction());

      await waitFor(() => expect(toast).toHaveBeenCalled());
      const [call] = toast.mock.calls.at(-1) as [
        { title: string; variant: string },
      ];
      expect(call.title).toContain("could not be stopped");
      expect(call.variant).toBe("error");
    },
  );

  it("tells an admin the job was already running rather than that the trigger failed", async () => {
    // A trigger the server declines because a run is already in flight is not
    // an error, and the action is to wait. Collapsing it into the failure
    // branch sends the admin looking for a fault that is not there.
    validatedPost.mockResolvedValue({
      success: true,
      data: { success: false, message: "already running", execution_id: null },
    });
    const { result } = renderControls();

    act(() => result.current.handleMainAction());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    const [call] = toast.mock.calls.at(-1) as [
      { title: string; variant: string },
    ];
    expect(call.title).toContain("already running");
    expect(call.variant).toBe("warning");
  });

  it("refreshes the card after a refused trigger", async () => {
    // The press was only possible because the card did not know about the run.
    // Until it does, it offers the same refused trigger instead of "Resume".
    validatedPost.mockResolvedValue({
      success: true,
      data: { success: false, message: "already running", execution_id: null },
    });
    const { result, queryClient } = renderControls();
    queryClient.setQueryData(["jobs"], [JOB]);

    act(() => result.current.handleMainAction());

    await waitFor(() =>
      expect(queryClient.getQueryState(["jobs"])?.isInvalidated).toBe(true),
    );
  });

  it("does not report a job as paused when nothing is running", async () => {
    // `is_paused` on a job with no run in flight describes the schedule, not
    // a run. Reading it alone turns the main button into "Resume" for a job
    // that has nothing to resume.
    const { result } = renderControls({ is_paused: true });

    expect(result.current.isAnyPaused).toBe(false);
    expect(result.current.mainButtonTitle).toBe("Trigger job now");
  });

  it.each([
    ["Resume", { is_running: true, is_paused: true }],
    ["Force stop the job now", { is_running: true, is_stopping: true }],
    ["End the job early", { is_running: true }],
    ["Trigger job now", {}],
  ])("labels the button %s", (title, flags) => {
    // The label is the only warning before the press, and the cascade order
    // is what keeps it honest: a stopping job that is also paused must read
    // "Resume", not "Force stop".
    const { result } = renderControls(flags);

    expect(result.current.mainButtonTitle).toBe(title);
  });
});

describe("the manually triggered run's finishing notice", () => {
  // These use `rerender` with new props rather than a fresh render: the whole
  // mechanism lives in refs set by the trigger's `onSuccess`, so a second
  // `renderHook` starts with `awaitingManualRun` false and asserts nothing.
  async function triggerThenReport(executions: JobExecution[]) {
    const { result, rerender } = renderHookWithQueryClient(
      ({ recent }: { recent: JobExecution[] }) =>
        useJobCardControls(JOB, 99, recent),
      { initialProps: { recent: [] as JobExecution[] } },
    );

    await act(async () => {
      result.current.handleMainAction();
    });
    await waitFor(() => expect(validatedPost).toHaveBeenCalled());
    // The "run started" toast is not what these tests are about.
    toast.mockReset();

    await act(async () => {
      rerender({ recent: executions });
    });
    return toast.mock.calls.map(
      ([call]) => call as { title: string; variant: string },
    );
  }

  it("a refused trigger stops the waiting state", async () => {
    // The server queued nothing, so there is no run of this press to wait for:
    // the next manual run in the list is somebody else's.
    validatedPost.mockResolvedValue({
      success: true,
      data: { success: false, message: "already running", execution_id: null },
    });

    const toasts = await triggerThenReport([execution({ id: 100 })]);

    expect(toasts).toEqual([]);
  });

  it.each(["PENDING", "RUNNING", "PAUSED"] as const)(
    "stays quiet while the run is still %s",
    async (status) => {
      // All three mean "not finished". Fall through them and the toast claims
      // the job completed the moment it starts, which is when it is least
      // true.
      const toasts = await triggerThenReport([execution({ id: 100, status })]);

      expect(toasts).toEqual([]);
    },
  );

  it("ignores a scheduled run that finishes while a manual one is awaited", async () => {
    // The list holds every recent execution, and on a 15-minute schedule a
    // scheduled run finishing first is the normal case. Without the
    // `triggered_by` filter the manual run is reported while still queued.
    const toasts = await triggerThenReport([
      execution({ id: 101, triggered_by: "system" }),
    ]);

    expect(toasts).toEqual([]);
  });

  it("ignores an execution that predates the trigger", async () => {
    // `manualRunBaselineIdRef` is the id of the newest execution at the moment
    // of the press, and `> baselineId` is what stops the *previous* manual run,
    // still in the list, being reported as this one.
    const toasts = await triggerThenReport([execution({ id: 99 })]);

    expect(toasts).toEqual([]);
  });

  it.each([
    ["SUCCESS", "run finished", "success"],
    ["RATE_LIMITED", "run was rate limited", "warning"],
    ["CANCELLED", "run stopped", "success"],
    ["FAILED", "run failed", "error"],
  ] as const)(
    "reports a %s run as its own outcome",
    async (status, title, variant) => {
      // Four endings that need four different actions from the admin: nothing,
      // wait for Riot, notice someone stopped it, go read the log. Collapsing
      // any pair into one message loses the action.
      const toasts = await triggerThenReport([execution({ id: 100, status })]);

      expect(toasts).toHaveLength(1);
      expect(toasts[0]?.title).toContain(title);
      expect(toasts[0]?.variant).toBe(variant);
    },
  );
});
