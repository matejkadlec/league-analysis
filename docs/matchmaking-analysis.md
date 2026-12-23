# Matchmaking Analysis

> **Authority:** Matchmaking analysis algorithm, lifecycle invariants,
> persistence contract, and credential/rate-limit failure behavior.
>
> **Maintenance:** Update when the product algorithm (spine size, anchoring,
> caching, averaging, call accounting), a lifecycle or persistence invariant, a
> failure-classification rule, or an operational caveat recorded here changes.
> Route signatures, schemas, and component internals live in
> `backend/app/features/matchmaking_analysis/` and
> `frontend/features/matchmaking/` and are not mirrored here.

> Analyzes matchmaking fairness by comparing the average win rates and average
> ranks of a player's allies vs enemies across their last N ranked matches.

## Product Question and Fairness Threshold

The analysis answers **"Is matchmaking fair for this player?"** by computing:

- **Average Ally Team Win Rate** — the average of per-match ally-team win
  rates across the analyzed matches
- **Average Enemy Team Win Rate** — the same for the opposing teams
- **Average Ally / Enemy Rank** — per-side means over the unique players'
  LP-equivalent rank values, with per-tier distribution buckets
- **Per-match Solo/Duo classification** — so the client can split the
  aggregate by scope (All / SoloQ / DuoQ)

If the win-rate numbers are close, matchmaking is fair. The product threshold
is a **3-percentage-point gap** (`winrateDiff >= 0.03` favorable,
`<= -0.03` unfavorable, otherwise "relatively fair").

### Run parameters

A run is parameterized (persisted in `matchmaking_analyses.params`, echoed on
every read; `NULL` = legacy = `{match_count: 10, end_date: null}`):

- **`match_count`** — spine size, **fixed at 10** for every new run (owner
  decision, LGA-140, 2026-11-16: 5 is too few, and a selectable count up to
  100 contradicted the calculation flowchart). The start card has no count
  control, and the API refuses any other value. The lower *completion* floor
  of 5 found matches is a different rule (see Spine and anchors). The start
  card states the cold-cache duration of a run, from the cost table under Call
  and count accounting. Runs stored while the count was selectable keep theirs
  (see Runs stored before LGA-140).
- **`end_date`** — optional UTC day; the spine becomes the last N matches
  played **on or before that day** (match-v5 `endTime` = exclusive next
  midnight UTC). This is what makes "run it for games a month back and compare
  against today" possible. It has two bounds (LGA-142):
  - the **start card** accepts days up to the viewer's own calendar date,
    read from their clock whenever the field changes, so "cannot be after
    today" is literally true and a card left open past midnight moves on;
  - the **API** rejects only a day that has not begun anywhere on Earth yet
    (later than UTC+14's today), so a client ahead of UTC can still send its
    own current day. The card's bound is never later than the API's, so a day
    the card allows is always accepted.

The resumed worker re-reads params from the run row — a restarted process has
no request payload.

---

## The Analysis Contract (Intentional Product Algorithm)

This algorithm is a deliberate product decision, not an implementation detail.
Changing any element below is a product change.

### Spine and anchors

1. Fetch the current player's **last N ranked Solo/Duo (queue 420) match
   IDs** (`endTime` only when the run has an `end_date`). This is always 1
   API call that cannot be skipped. These N matches are the **spine**; all
   subsequent work is relative to them. **Floor: 5 found matches** — a
   backdated window that yields fewer than requested but at least 5 still
   completes (failing it would break the month-back use case); below 5 the
   run fails `not_enough_matches`.
2. **Each spine match has its own anchor timestamp** — that match's effective
   `game_start_timestamp` (its `game_start_timestamp_source` distinguishes an
   actual Riot start from a preserved legacy creation-time fallback). A spine
   match whose timestamp cannot be resolved is skipped.
3. A participant's win rate is their record over their **last 10 ranked
   matches at the anchor time** (`endTime = anchor_ms // 1000 + 1`), so it
   reflects their strength when they played with the current player, not
   today. Fewer than 10 available matches at the anchor is tolerated: all
   available matches are used.
4. **The spine match itself is never in that sample** (owner decision,
   LGA-140). It is the game being judged: counting it put the analyzed
   player's own result into every participant's rate, which moved the gap by
   about `10 pp × (2p − 1)`, p being the analyzed player's spine win rate (a
   7–3 record alone read about +4 pp, past the fairness threshold). Both the
   database read and the Riot match list ask for 11 matches and drop the spine
   match wherever it sorts. Only the anchoring match is left out: a player met
   again in an older spine match can still have that one in their sample.

### Win-rate caching rule

Participant win rates are **cached by PUUID** (`_winrate_cache`). A player who
appears in several spine matches has their win rate computed **once**, at the
anchor of the first spine match in which they are encountered (spine matches
are processed most-recent first), and that value is reused for their later
appearances. Win rates are **not** recomputed per spine match.

### Averaging

Average of averages of averages:

1. Per player: wins / matches over their ≤10 anchored matches (the spine match
   left out).
2. Per spine match: mean of the 4 teammate win rates and mean of the 5 enemy
   win rates. The analyzed player is **excluded from their own side** (they
   are the constant in every lobby; including them diluted teammate quality)
   — runs stored before this exclusion averaged them in, so cross-boundary
   ally figures shift slightly. The same exclusion applies to Recent Form
   and the rank averages/tier buckets.
3. Final: **10%-trimmed mean** of the N per-match ally averages and of the N
   per-match enemy averages → `{ team_avg_winrate, enemy_avg_winrate }`. The
   trim count is floored (`int(N × 0.1)`), so runs under 10 sided matches are
   effectively plain means; 10–19 drop the single most extreme match from each
   end, 20–29 drop two, 30 drops three. The client's SoloQ/DuoQ recomputation applies the same
   rule (`trimmedMean`, fixtures shared with the backend); the "All" scope
   always displays the stored aggregate, never a client recomputation. Runs
   stored before the trim are plain means — cross-boundary history
   comparisons can shift by up to about a point.

### Recent-form performance (zero extra API calls)

Each participant's trailing form is read from **exactly the matches their
win rate counted** (the winrate pass records its sampled match IDs), after
that pass has persisted any API-fetched matches — so the read is DB-only,
adds no Riot calls, and can never describe a different window than the
win-rate figure beside it. Per
player: **median** per-game KDA (a single stomp skews a mean at this sample
size), mean kill participation, mean team-damage share; the two ratios are
averaged only over the games that carry them (older stored rows may lack the
columns). Per spine match, each side's players are averaged per metric and
persisted on `per_match` (`team_kda`, `team_kill_participation`,
`team_damage_share` + enemy counterparts, nullable); the client aggregates
scopes with the same trimmed mean. These three metrics were chosen by
measuring predictive signal on production data (trailing damage share AUC
0.530, KDA 0.519, kill participation 0.515 vs winrate 0.502 ≈ chance).

### Participant ranks (nearest-snapshot rule)

Each unique participant gets one Solo/Duo rank per run, resolved
snapshot-first against `core.player_leagues`:

1. The stored snapshot **nearest the run's reference time** (now for latest
   runs, the chosen day for backdated runs) is reused without an API call
   when it falls inside the freshness window — 24 h for latest runs, ±14 days
   around `end_date` for backdated runs.
2. Otherwise one league-v4 call fetches the current entry, and — for
   **non-tracked players only** — persists it as a new snapshot, so backdated
   runs get progressively more period-accurate as the tool is used. Tracked
   players are never written here: Match Fetcher owns their snapshot cadence,
   and an analysis-time snapshot inside its before/after observation window
   would downgrade LP attribution to `counter_mismatch` (`match_lp.py`).
3. An empty league read makes the player **UNRANKED**; UNRANKED players are
   excluded from the averages and counted in their own tier bucket. A *failed*
   read does the same and also counts the player as degraded (see Failure
   Classification).

Every Riot call of a run is routed explicitly, never by the client's defaults:
MATCH-V5 by the region of the analysed player's stored platform, LEAGUE-V4 by
the platform of the first spine match the participant is met in (ranks are
cached per player for the run). A rank asked of the wrong platform is not an
error — Riot answers `200 []` — so a default route silently turns a whole
lobby UNRANKED, and a participant who has since left that platform still
reads UNRANKED.

Ranks are mapped to one LP-equivalent scalar
(`tier_index × 400 + division × 100 + LP`; MASTER+ = `2800 + LP`) in
`ranks.py`; the frontend formatter mirrors the scale and shared test fixtures
guard drift. `rank_freshness` records how many ranks were period-accurate vs
current-day so the UI can caption backdated runs honestly — historical rank
data starts as "today's ranks" and improves with use. A live read is judged
against the same window its stored snapshot will be judged by, so an identical
rerun reports the same split instead of flipping current-day to period-accurate.

Results also persist `player_ranks` (rank per unique participant, keyed by
puuid) and per-match `ally_puuids`/`enemy_puuids`/`win` (the analyzed
player's own result, read from the already-stored match), so the client
re-slices the rank averages, tier distribution, the analyzed player's W–L
record, and the lobby-vs-own-rank gap for the SoloQ/DuoQ scopes without
another fetch. `ally_puuids` includes the analyzed player for completeness, but every
aggregate excludes them: they are the constant in every lobby, so counting
them would dilute teammate quality with the one player matchmaking never
chose. Their own result is reported separately — the W–L record and the
lobby-gap line (their rank vs the other nine players' average), which is why
`player_ranks` always carries their rank. Duo classification also ignores
them, because they appear in every spine match. Runs stored before these keys
existed fall back to the run-wide figures, and the card captions that
fallback.

### Duo classification (heuristic)

A spine match is classified **DuoQ** when any non-analyzed player appears on
the analyzed player's team in at least `max(2, ceil(N × 0.15))` of the N spine
matches found (`classify_duo_matches`, `duo_partner_threshold`; pure, zero API
calls — computed from stored participants). Riot's match-v5 carries no party
data, so this is a deliberate co-occurrence heuristic. Chance repeats grow
with the window, so the threshold grows with it (owner decision, LGA-140): a
fixed 2 over-classified a 100-match run and removed those chance repeats from
the ally averages. At the fixed N = 10 it is 2; the scaling keeps the rule
right if N ever changes. `per_match` retains the flags so the rule can be
tightened later without refetching.

### Call and count accounting

With N spine matches (formulas in `theoretical_max_requests`):

- `players_analyzed` = **9N + 1** unique-slot maximum (current player + 9
  others per spine match).
- `matches_analyzed` = N + 9N × 10: the basis size shown in the UI; every
  player's win-rate model uses ≤10 matches.
- The internal additional-match-detail workload is N spine details +
  9N participants × 10 sample details — the spine match is in no sample.
- MATCH-V5, on the regional host: `(1 + 9N) + N + 90N` = **100N + 1**
  (`match_v5_max_requests`).
- LEAGUE-V4, on the platform host: one call per unique player, **9N + 1**
  (`league_v4_max_requests`).
- Theoretical maximum without any DB cache: **109N + 2**
  (`theoretical_max_requests`). `requests_saved` is this maximum minus actual
  API calls made.

Riot's application limits apply per routing host ([riot-api.md](riot-api.md)),
so the two hosts spend separate budgets, and a cold run takes as long as the
busier host needs at the development key's 100 requests / 120 s: MATCH-V5's
calls alone (LGA-147).

| N | MATCH-V5 requests | LEAGUE-V4 requests | Total requests | Cold duration |
| --- | --- | --- | --- | --- |
| 10 | 1,001 | 91 | 1,092 | about 20 min |

The duration is the development-key long window with nothing else spending
the budget; a warm cache is much faster, and a concurrent update is slower.
The start card shows the same figure (`estimateColdRunMinutes`), and tests on
both sides read this table, so a formula that drifts from it fails the gate.

### Runs stored before LGA-140

Stored runs are never recomputed, so Analysis History mixes runs made under
the older rules with runs made under the current ones. A comparison across
that boundary is approximate, in three ways:

- **Spine size.** Older runs may cover 10 to 100 matches; their history row
  and result caption still show their count. A larger spine trims more
  matches (see Averaging) and reaches further back in time.
- **Duo rule.** Older runs flagged a teammate met twice as a duo partner
  whatever the spine size. On a 10-match run that is the current rule; on a
  larger one it flagged more DuoQ matches and removed more allies from the
  ally averages than the scaled threshold does. The client's SoloQ/DuoQ rank
  slices follow the rule the run was completed under, which its stored ally
  tier counts reveal.
- **Spine match in the sample.** Older runs counted the spine match in every
  participant's win rate, which pulled the gap toward the analyzed player's
  own record by about `10 pp × (2p − 1)`. A run with a winning record reads
  more favourable than the same games analyzed today, a losing one less.

---

## DB-First Data Access

The analysis checks the database before every Riot call:

- **Match lookup**: use any `core.matches` row if present; otherwise fetch from
  the API and **persist the match** for future runs.
- **Win-rate shortcut**: if `core.match_participants` joined with
  `core.matches` yields ≥10 rows other than the spine match for the player
  with `queue_id = 420`, `game_start_timestamp <= anchor`,
  `fully_analyzed = true`, the win rate is computed entirely from the DB —
  saving up to **11 API calls** for that player (1 match-list call + 10 match
  details, per the accounting above).
- With <10 DB rows, the match-ID list comes from the API and each match is
  still checked in the DB before a detail fetch.

A fully warm cache (matches **and** fresh rank snapshots) therefore completes
a run with 1 API call (the spine list). Rank snapshots warm separately from
matches: the first run after the extension pays up to 9N+1 league calls even
over a warm match cache.

---

## Lifecycle Invariants

### Run ownership

Every run belongs to the account that started it (`user_id`, NOT NULL, revision
`20260822_0030`), and every query -- read, attach, cancel, delete -- is scoped
to it. Before that, a run was identified by `(puuid, created_at)` alone, and
`created_at` is returned by the status and history endpoints: reflecting one
field back was enough for any signed-in account to cancel another's running
analysis or permanently delete their completed record.

The scope is not applied per endpoint. `MatchmakingAnalysisService` takes the
owner in its constructor, resolved once in `dependencies.py` from
`CurrentUserDep`, so an endpoint cannot be written that forgets it. The
background worker constructs its own service with the same owner rather than
inheriting an ambient one.

### DB-first start

`POST /matchmaking-analysis/start` returns the **persisted active run before
any Riot preflight**. `start_analysis` attaches to an existing active row when
one exists; otherwise it inserts a `pending` row and relies on the partial
unique index `uq_matchmaking_analyses_active_puuid` (at most one `pending`,
`in_progress`, or `waiting_rate_limit` row per `(user_id, puuid)`) to resolve
concurrent starts — the loser of the race attaches to the winner's row. Both
the attach and the index are scoped to the calling account, so the race being
resolved is between one account's own concurrent starts; another account
analyzing the same player gets its own run. The start
response carries the exact run identity `(puuid, created_at)`; the frontend
seeds its state from it and polls that exact identity.

The minimum-match Riot preflight happens inside the background run, so the
start request stays bounded; an insufficient history becomes a retryable
`failed` run (`not_enough_matches`), not a start error.

### Restart-resume (deliberate, and deliberately not startup recovery)

If the server restarts mid-run, the analysis row remains active with
`completed_at = NULL`. Shutdown can cancel the worker **before**
`_run_analysis` sets `started_at`, so a resumable row may still be `pending`
with `started_at = NULL` — treat that state as resumable, not stranded.
Nothing resumes it on its own: the next status poll of that run (or an
explicit start, which attaches to it) relaunches its worker, so a run whose
page nobody opens stays active without one. The status read therefore has a
side effect, by design.

The resumed worker keeps every finished participant (LGA-129). Each
participant's progress flip and their **sample** — win rate, the match IDs it
counted, rank value, tier and freshness basis, and whether a Riot read failed
for them — are written in one UPDATE, the sample appended to
`participant_samples` (JSONB, revision `20261123_0036`). On resume the worker
restores those samples into its caches before it walks the spine again, so a
participant already marked done costs no Riot call and the bar moves only for
work actually left; Recent Form is re-read from the stored sample matches,
database-only. A participant the worker finished after a spine shift (a
latest-matches run whose player played a new game meanwhile) is restored only
while they are still in the new spine. `started_at` is set with `coalesce`, so
the original start survives, and `rate_limit_reset_at` is cleared, since the
resumed worker is not waiting. A finished run (completed, failed, cancelled)
keeps no samples: every terminal write clears the column. `requests_saved`
counts only the calls of the worker that finished the run.

Rows left active by a version without samples resume as before: their
participants marked done are read again, mostly from the database. So is a
sample from before LGA-140, recognized by the participant's first spine match
among its match IDs, so one run never mixes both sampling rules.

### One worker per run

The run registry (`_running_analyses`) is process-local, and a backend that
outlived a restart is invisible to the new one, so a registry miss is not
proof that no worker runs. Every worker holds the run's **lease** for its whole
life: a session-level PostgreSQL advisory lock
(`pg_try_advisory_lock(namespace, key)`, the key a digest of the run identity,
`worker_lease.py`) on a connection of its own, closed rather than pooled when
the worker ends, so a dead process leaves no lease behind. A status poll or an
attaching start re-arms a run only when this process has no live worker for it
**and** `pg_locks` shows no lease held; a worker that still finds the lease
taken exits without touching the run, which covers two processes passing that
check at once.

Startup recovery (`_cancel_orphaned_player_syncs` in the jobs scheduler)
**deliberately excludes** `core.matchmaking_analyses`: this table has the
opposite contract from `jobs.player_sync_runs`, and cancelling active rows at
boot would discard resumable progress.

### Progress format

`puuid_progress` (JSONB) maps `"{puuid}:{match_id}"` keys to booleans — one
key per participant slot per spine match, pre-populated after the spine is
known and flipped true per player once their whole sample (win rate, form,
rank) is read, in the same UPDATE that stores the sample. The model column
comment (`{puuid: true/false}`) is stale; this composite-key description is
authoritative. Progress counts shown to the client are
`sum(values) / len(keys)`.

### Cancellation

Cancellation targets the exact `(puuid, created_at)` run **belonging to the
calling account**, persists a terminal `cancelled` record (retained for
diagnostics), then stops that worker. A run the caller does not own is not
found rather than refused, so the response says nothing about whether somebody
else is analyzing that player. Matches fetched so far stay persisted; a new
start remains retryable.

---

## Failure Classification

Failures persist a stable client-safe `error_code`/`error_message`; raw
provider or internal text is never returned to the browser. The rate limiter is
released and the in-process task deregistered on any crash.

**Credential failures are never optional data.** Any `AuthenticationError`
re-raises even on optional cache-filling fetches
(service.py `_api_fetch_match_ids` / `_api_fetch_match`: auth errors bypass
the `required` check) and terminates the run with
`error_code=RIOT_API_KEY_INVALID`. Required fetches propagate every failure. A
`ForbiddenError` is not a credential failure: the client raises it only when a
re-check does not show the key rejected
([riot-api.md](riot-api.md#2-credential-precedence-and-health-authority)), so it
counts like any other failed read.

**On an optional fetch only a `404` is "no data".** Any other failure (5xx
after the client's own retries, a timeout, a 400, a 403 with a working key, an
exhausted 429 budget) still returns nothing to the caller, but is counted. A
participant is **degraded** when such a failure happens while their win rate or
rank is being read:

- When the failed read belonged to the win rate (the match-ID list or a match
  detail), the win rate is kept only if it rests on at least 5 matches
  (`MIN_WINRATE_SAMPLE_AFTER_FAILED_FETCH`). The spine match is always stored,
  so the old fallback was often that single game — 100% for the allies of a
  won match and 0% for the enemies. A failed rank read alone leaves the win
  rate as it is and shows the player UNRANKED.
- The count is persisted as `results.degraded_players` and shown on the result
  card. Runs stored before the count existed carry no key, which is not zero.
- When more than 10% of the participants are degraded
  (`MAX_DEGRADED_PLAYER_SHARE`), the run does not complete: it fails as a
  retryable `riot_service_error`. The check also runs after every spine match
  against the most players the run can still sample, so an outage ends the run
  early instead of after the whole spine.
- A failure in the optional prefetch of a spine match belongs to no
  participant; that match is fetched again as a required call unless its
  participants are already stored.

Because analysis status travels inside successful HTTP-200 polling bodies, the
original Riot 401/403 can never reach the browser as an HTTP status. The
frontend must read the persisted `error_code`; the shared Axios interceptor
recognizes `RIOT_API_KEY_INVALID` in lifecycle payloads and refreshes the
backend-owned credential-health state. Accepting, polling, or completing an
analysis never marks the key valid — only a direct Riot response is credential
evidence (see [riot-api.md](riot-api.md)).

---

## Rate Limiting

Rate limiting is entirely reactive. The Riot client waits out the windows
it reads from Riot's rate-limit response headers; a 429 that still lands waits
`Retry-After` and retries up to 10 times per call before the run fails with a
rate-limit error code. The analysis no longer yields to Player Updater or
Match Fetcher — the limiter that arranged that was deleted with its table (see
[riot-api.md](riot-api.md)).

While this policy waits out a 429 that reached it, the run stays active as
`waiting_rate_limit` with `rate_limit_reset_at` set by the wait helper; a later
successful provider request returns it to `in_progress` and clears the
timestamp. The Riot client's own sleeps — pacing itself inside a window it read
from the response headers — happen below this policy and leave the run
`in_progress`, so `waiting_rate_limit` under-reports the time spent waiting.

**Clock caveat:** `rate_limit_reset_at` is one window's reset, not the run's,
so it must **never be presented as an analysis completion clock**. The UI shows one continuous
whole-run ETA that interpolates between backend-authoritative player
milestones (using the 100-request/120-second long window and a representative
warm-cache workload) and caps the projection at 99%; only authoritative
completion reaches 100% and triggers result/history refresh.

---

## Frontend Contract Essentials

- The global current player is the **reference player** and seeds the page only
  when no local target has been chosen. The **analyzed player** is local to
  Matchmaking Analysis and is encoded in that route's PUUID; selecting or
  discovering it never changes global current-player context and never tracks
  it. The action, latest result, active run, and history are all keyed by that
  analyzed PUUID so changing targets cannot relabel another player's run.
- The result is two cards in one row (LGA-135): **Win Rates & Verdict** (the
  scope selector, both sides' win rates, the gap, the record, the verdict and
  Recent Form) and **Ranks** (average ranks, the lobby gap and the tier
  distribution). The scope picked on the first re-slices the second, and both
  name the run they show: `Latest run` or `Selected run`, its time and its
  window. They show the latest completed run until a history row is picked,
  after which they read that exact `created_at` through the status endpoint.
  The pick is held with the PUUID it was made for, and is released when that
  record is deleted, so it can never outlive its run or follow the viewer to
  another player.
- **Analysis History** sits under the result as a full-width disclosure with
  the run count in its heading, closed by default; its open state is
  remembered only with optional-storage consent
  (`league_analysis_matchmaking_history_open`). The row the result cards show
  is marked `Shown`, and the list scrolls inside its own region.
- A gap reads the same everywhere it is printed: green with `✓` when the
  teammates are ahead by at least the fairness threshold, red with `✗` when
  the opponents are, and uncoloured with `≈` inside it, always with its sign.
  The win rates themselves are plain figures, so a stronger enemy side is
  never drawn in the colour that reads as good news.
- Matchmaking Analysis and the sidebar reuse the same one-field player selector:
  stored suggestions include their server, while a new `Name#Tag` asks for a
  server only before the non-tracking discovery request.
- The component polls the exact `created_at` run every 3 seconds, rehydrates an
  active run on reload, and keeps the `X / N×10` count backend-authoritative
  (the fallback expectation before progress keys exist is
  `params.match_count × 10`).
- **DB-only fast flow** detection: a run that completes without ever being
  observed `in_progress`/`waiting_rate_limit`, or with backend progress still
  < 10, plays the artificial fast animation
  (`!state.sawInProgress || state.lastBackendProgress < 10` in
  `matchmaking-analysis-session.tsx`, state in
  `matchmaking-analysis-state.ts`). There is no status-string check
  against a previous `pending` value.
- `failed` runs stay visibly retryable; provider rate-limit terminology is not
  exposed.

---

## Edge Cases

| Scenario                                      | Handling                                                        |
| --------------------------------------------- | --------------------------------------------------------------- |
| Player has <5 ranked matches in the window    | Fast start succeeds; background run becomes retryable `failed`  |
| 5 ≤ found < requested (sparse backdated window) | Run completes over the found matches; `matches_requested` records the ask and `spine_matches_found` the reality, so the card can caption "8 of 30" |
| League read empty for a participant           | Player counted UNRANKED; excluded from rank averages            |
| Optional Riot read fails (not a 404)          | Participant counted degraded; a win rate whose own read failed is kept only over ≥ 5 matches; count shown on the card |
| More than 10% of participants degraded        | Run becomes retryable `failed` (`riot_service_error`)           |
| End date after the viewer's local today       | Start card refuses it before sending                            |
| End date past UTC+14's today                  | The API rejects it                                              |
| Player not found in first spine match         | `failed` with safe classification (`player_not_in_match`)       |
| Riot 429                                      | Wait internally with continuous total ETA; retry up to 10 times |
| Riot rejects the key during **any** call (401, or a 403 the re-check confirms) | Run terminates with `RIOT_API_KEY_INVALID`; global warning header appears |
| Riot 403 on one request, key still accepted   | Optional read: participant counted degraded; required read: run becomes `failed` (`riot_service_error`) |
| Riot 404 on an **optional** fetch             | That match/player is skipped; available data is used            |
| Riot failure on a **required** fetch          | Error propagates; run becomes `failed`                          |
| DB connection error                           | Exception propagates; run marked `failed`                       |
| Browser reload during analysis                | Exact persisted run rehydrated; polling continues               |
| Server restart during analysis                | Active record remains; the next poll or start resumes it, finished players restored |
| Worker of an older process still alive        | Its lease blocks a second worker; the run resumes once it is gone |
| Same player in multiple spine matches         | Win rate computed once at first-encounter anchor, cached by PUUID |
| Analysis already running for player           | Unique active row is returned; no duplicate task is created     |
| Exact run cancelled                           | Terminal `cancelled` record retained; fetched matches kept      |
| Background task crash                         | Marked `failed` safely; rate limiter released                   |
