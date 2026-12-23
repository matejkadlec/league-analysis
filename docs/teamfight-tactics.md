# Teamfight Tactics: Ranked and Normal Support (LGA-60)

> **Status:** Owner-approved LGA-60 contract (2026-12-23). Nothing in this
> document is implemented yet. The owner's choices are recorded under
> [Owner decisions](#owner-decisions). The match contract is Riot's documented
> one until the fixtures are captured
> ([What was verified](#what-was-verified-and-how)).
>
> **Authority:** This document is the first-release contract for Teamfight
> Tactics (TFT) support. It changes no runtime behavior by itself.
> Code, tests and the reviewed Alembic revisions become the mechanical
> authority when the implementation tickets land, and the durable parts move
> into [`riot-api.md`](riot-api.md), [`database.md`](database.md) and
> [`jobs.md`](jobs.md) with them.

## Goal and boundaries

A tracked player's Ranked and Normal TFT games, and their TFT rank, become
visible next to their League of Legends data: one page, built from stored data,
that answers "how is this player doing in the current set".

- **Queues:** Ranked (`1100`) and Normal (`1090`). Double Up, Hyper Roll, the
  PvE and event modes and custom games are inspected only as far as Riot
  forces it (see [No queue filter](#no-queue-filter)) and never stored as
  matches.
- **Sets:** the set that is live at the first release (Set 19) and later ones.
  Older sets are not backfilled.
- **Completed games only.** Nothing reads a game in progress, and nothing is
  shown that Riot's TFT policy reserves (see
  [Policy constraints](#policy-constraints)).
- **League of Legends is untouched.** No League table, read path, queue list or
  rate-limit rule changes. A League page shows no TFT row and a TFT fault never
  stops a League sync.
- **One Riot key, one identity.** TFT uses the stored key and the stored
  players. There is no second key and no second player table.

## What was verified, and how

All sources were read on 2026-12-23. Each fact below is marked by how it is
known, because Riot's pages disagree with its own API in several places.

| Mark | Meaning |
| --- | --- |
| **Documented** | Stated in Riot's API reference (`developer.riotgames.com/apis`), the [TFT docs](https://developer.riotgames.com/docs/tft), the [general policies](https://developer.riotgames.com/policies/general) (last updated 2025-05-29) or the [portal docs](https://developer.riotgames.com/docs/portal) |
| **Observed** | Seen in a live response: Riot's platform host `eun1.api.riotgames.com` with the session's key, Data Dragon `16.24.1`, and `static.developer.riotgames.com/docs/lol/queues.json` |
| **Unverified** | Could not be observed from the analysis session and must be settled by [captured fixtures](#fixtures-first) before code depends on it |

**The limit of this analysis:** the session could call Riot's platform host but
not a regional host (`europe.api.riotgames.com` answered `401`: no credential
there). `tft-match-v1` lives on regional hosts, so **no TFT match payload was
observed**. The match contract below is Riot's documented one, and the first
implementation step replaces "documented" with "observed".

## Riot contract

### Endpoint matrix

| API | Route | Host | First release | Notes |
| --- | --- | --- | --- | --- |
| `tft-match-v1` | `GET /tft/match/v1/matches/by-puuid/{puuid}/ids` | regional | **Used** | Query: `start` (default 0), `count` (default 20, maximum not stated), `startTime` and `endTime` in epoch seconds. No queue or type filter |
| `tft-match-v1` | `GET /tft/match/v1/matches/{matchId}` | regional | **Used** | One match with all eight participants |
| `tft-league-v1` | `GET /tft/league/v1/by-puuid/{puuid}` | platform | **Used** | One entry per TFT ladder the player is placed in; `[]` when unranked (observed) |
| `tft-league-v1` | `/challenger`, `/grandmaster`, `/master`, `/entries/{tier}/{division}` | platform | Not used | Ladder pages; no leaderboard is planned |
| `tft-league-v1` | `/rated-ladders/{queue}/top` | platform | Not used | Hyper Roll ladder; answers `404` (observed) |
| `tft-summoner-v1` | `GET /tft/summoner/v1/summoners/by-puuid/{puuid}` | platform | **Not used** | Returns the same icon, level and revision date as SUMMONER-V4 for the same PUUID (observed); the Player Updater already stores them |
| `tft-status-v1` | `GET /tft/status/v1/platform-data` | platform | Not used | Maintenance and incident notices |
| `spectator-tft-v5` | `GET /lol/spectator/tft/v5/active-games/by-puuid/{puuid}` | platform | **Never** | Live games: outside the product's policy boundary, and `403` for this key (observed) |
| `account-v1` | `GET /riot/account/v1/region/by-game/tft/by-puuid/{puuid}` | account cluster | Not used | The documented way to resolve a player's active TFT region; kept as the fallback named under [Identity](#identity-tracking-and-platform) |

### Routing

`tft-match-v1` uses the same four regional hosts and the same platform grouping
as MATCH-V5 (documented: AMERICAS serves NA, BR, LAN, LAS; ASIA serves KR, JP;
EUROPE serves EUNE, EUW, TR, ME1, RU; SEA serves OCE, SG2, TW2, VN2).
`tft-league-v1` lists the fifteen platforms the `Platform` enum already holds,
ME1 included and PH2 and TH2 absent. The existing `get_region_by_platform()`
and both host builders therefore serve TFT unchanged
([`riot-api.md`](riot-api.md#routing)).

The routing tables in the TFT docs are stale: they still list PH2 and TH2 and
omit ME1 and the SEA host. The API reference is the authority.

### Queues, game types and sets

| Queue | Riot's name (`tft-queues.json`, observed) | `queueType` | First release |
| --- | --- | --- | --- |
| `1100` | RANKED | `RANKED_TFT` | **Stored** |
| `1090` | NORMAL | `NORMAL_TFT` | **Stored** |
| `1160` | DOUBLE UP | `RANKED_TFT_DOUBLE_UP` | Skipped (a later decision: teams of two, shared placements) |
| `1220` | Tocker's Trials | `PVE_PUZZLE_TFT` | Skipped |
| `3000`, `3020` | CUSTOM - NORMAL, CUSTOM - DOUBLE UP | `NORMAL_TFT`, `RANKED_TFT_DOUBLE_UP` | Skipped; custom games also need a player's opt-in before they may be shared ([`public-release.md`](public-release.md)) |
| `1110`, `1111`, `1210` | Tutorial, test games, Choncc's Treasure (`queues.json` only) | none | Skipped |

- **The queue id decides, never `queueType` or `tft_game_type`:** the custom
  queue `3000` carries the same `queueType` as Normal.
- The two static lists disagree. `queues.json` has no `1160`, `1220`, `3000` or
  `3020`; `tft-queues.json` has no `1110`, `1111` or `1210`. The product names
  its two queues itself ("Ranked", "Normal").
- TFT queue ids stay out of `QueueType` and `PRODUCT_SUPPORTED_QUEUE_IDS`:
  those are League's catalogue and League's allowlist, and
  `backend/tests/test_queue_catalogue.py` already records that "TFT is not a
  League match". TFT gets its own two-entry allowlist.
- A match names its set in `tft_set_number` and `tft_set_core_name`
  (documented). Static data of the live set uses `19` in its identifiers
  (`DA_19_Ahri`, `Standard19`; observed), and Riot dates the first release of
  the new client, "Set 19.1", to 2026-12-01. The values a Set 19 match carries
  are unverified.

### Match payload (documented)

| Object | Fields |
| --- | --- |
| `metadata` | `data_version`, `match_id`, `participants` (eight PUUIDs) |
| `info` | `queue_id`, `tft_set_number`, `tft_set_core_name`, `tft_game_type`, `game_datetime`, `gameCreation`, `game_length` (seconds, float), `game_version`, `endOfGameResult`, `mapId`, `gameId`; deprecated: `queueId`, `game_variation` |
| `info.participants[]` | `puuid`, `riotIdGameName`, `riotIdTagline`, `placement`, `level`, `last_round`, `gold_left`, `players_eliminated`, `total_damage_to_players`, `time_eliminated` (seconds, float), `win`, `companion`, `traits`, `units` |
| `traits[]` | `name`, `num_units`, `style` (0 none, 1 bronze, 2 silver, 3 gold, 4 chromatic), `tier_current`, `tier_total` |
| `units[]` | `character_id`, `tier` (star level), `rarity` ("does not equate to the unit cost"), `itemNames`, `items` (integers), `name` (often blank), `chosen` |
| `companion` | `content_ID`, `item_ID`, `skin_ID`, `species` |

- **No augments.** The documented participant has no augment field, so the
  first release shows none (see [Policy constraints](#policy-constraints)).
- **No team field.** The documented participant has nothing that pairs Double
  Up partners, one more reason to leave `1160` for later.
- Riot's APIs omit empty and zero values (documented, portal docs), so every
  field except the identifiers and `placement` must be optional on the DTO.

### League payload (observed)

`GET /tft/league/v1/by-puuid/{puuid}` returned one `RANKED_TFT` entry with
`puuid`, `queueType`, `tier`, `rank`, `leaguePoints`, `wins`, `losses`,
`hotStreak`, `veteran`, `freshBlood`, `inactive`; the documented `leagueId` and
`miniSeries` were absent. Tiers are League's ten, Iron to Challenger, with
divisions I to IV (`tft-regalia.json` adds a "Provisional" emblem). A
`RANKED_TFT_TURBO` entry would carry `ratedTier` and `ratedRating` instead of a
tier (documented); its ladder is gone.

### Rate limits (observed)

| Scope | Limit |
| --- | --- |
| Application, per routing value | 20 requests per second and 100 per 2 minutes (the personal-key limits the portal documents) |
| `tft-league-v1` by PUUID | 20,000 per 10 s, 1,200,000 per 10 min |
| `tft-league-v1` ladder pages | 30 per 10 s and 500 per 10 min (apex), 250 per 10 s (entries) |
| `tft-summoner-v1` by PUUID | 1,600 per minute |
| `tft-match-v1` | **Unverified**: no regional response was observable |

The application window is the binding one. TFT matches share the regional
host's window with MATCH-V5, and the TFT league call shares the platform
host's window with LEAGUE-V4 and SUMMONER-V4.

### Documented versus observed

| Topic | Riot documents | Observed | Consequence |
| --- | --- | --- | --- |
| League entry `wins` and `losses` | "First placement" and "Second through eighth placement" | Among 46 Challenger and Diamond I entries on EUN1, `wins / (wins + losses)` ran from 0.50 to 0.74: top-four and bottom-four finishes | Never label either number. Placement statistics come from stored matches; only the sum, the ranked games played, is used |
| League `leagueId`, `miniSeries`; ladder `leagueId`, `name` | Listed | Absent | Optional and unused |
| Data Dragon TFT version | Top-level `version` becomes `19.1.0` | Files say `16.24.1`; `versions.json` has no `19.x`; `cdn/19.1.0/` answers `403` | TFT assets use League's Data Dragon version list |
| Removed static files | `tft-hero-augments.json`, `tft-region-portals.json` removed | Both answer `403` | Not used |
| Hyper Roll ladder | Route listed | `404` | `RANKED_TFT_TURBO` is ignored |
| Platforms in the TFT docs | PH2, TH2; no ME1, no SEA host | API reference lists ME1 and SEA | The API reference wins |

### No queue filter

The id list cannot be filtered by queue. A match's queue is known only after
its detail request, so **every TFT game a tracked player finishes costs one
detail request once**, whatever its queue. Two rules follow:

- The fetcher inspects each new match and stores it or records it as skipped,
  so no match is ever requested twice
  ([`tft.skipped_matches`](#tables)).
- A player who mostly plays Double Up costs requests without producing rows.
  That is the accepted price of the missing filter.

### What a sync costs

| Situation | Requests |
| --- | --- |
| Tracked player with nothing new | 2 per run: one league entry (platform host), one id page (regional host) |
| Each new TFT game, any queue | 1 more (the match detail) |
| First sync of a player with N games in the live set | 1 + id pages + N; at 100 per 2 minutes, 300 games take about six minutes of an otherwise free window |

## Static data

Observed in Data Dragon `16.24.1`, a release of the new format (Riot's "TFT
Unreal" pipeline; `16.23.1` was the first, `16.22.1` is the old format). Per
the owner's note on LGA-60, only the new format is supported.

- **Files:** `cdn/<version>/data/en_US/tft-champion.json` (94 units with `id`,
  `name`, `cost`, `tier` and a square `icon`), `tft-trait.json` (50),
  `tft-item.json` (170), `tft-augments.json` (346), `tft-tactician.json`
  (2,061), `tft-regalia.json`, `tft-queues.json`, `tft-stage-round-data.json`.
- **Images:** `cdn/<version>/img/<group>/<file>` with the group and file named
  in each entry (`tft-champion`, `tft-trait`, `tft-item`, `tft-regalia`). The
  frontend's image allowlist already covers `ddragon.leagueoflegends.com/cdn/**`.
- **Identifiers are opaque.** The files mix `DA_19_Ahri`, `DA_Gnar19`,
  `DA_AdaptiveHelm` and `DA_Akali_TrueDamage19_UniqueTrait`; nothing may be
  parsed out of an id. Unit cost comes from the static `cost` (values 1 to 5
  and 7), never from the match's `rarity`.
- **Each release holds the live set only.** A previous set's names and icons
  exist only in the release that was current while it was live.
- **Riot's stated caveats (documented):** image sizes vary and must not be
  assumed, an image name can be empty, descriptions use a new markup, and the
  key under `tft-stage-round-data.json` (`Standard19`) changes per set and mode.
- **Unverified:** whether a match's `character_id`, trait `name` and
  `itemNames` equal these static ids under the new client. The legacy client
  used `TFT16_Ahri`-style ids. This is the largest open point of the analysis.

**Handling**

1. The frontend loads the three catalogues it needs (units, traits, items)
   server-side, at the Data Dragon version the root layout already resolves,
   caches them like `versions.json`, and hands the page a compact lookup:
   id to name, icon and cost.
2. **An unknown id never breaks a row.** It renders a neutral tile with the
   readable tail of the id as its name. That covers a lagging Data Dragon, a
   mapping surprise and a match from an older set.
3. Rank emblems come from `img/tft-regalia/<Tier>.png`.
4. Nothing static is stored in PostgreSQL or vendored into the repository: a
   set lasts about four months and a vendored copy would be stale by design.
5. The browser suite stays network-free: the loader needs a deterministic
   offline path, as `DDRAGON_VERSION` is for the version
   ([`riot-api.md`](riot-api.md#6-data-dragon)).

**Set rollover**, about three times a year, is the one recurring duty:

1. Record the last Data Dragon version of the ending set in a reviewed
   constant, so its stored matches keep their names and icons.
2. Check that fresh matches carry the new set number. Ingestion needs no
   change: it accepts every set from the first supported one on, and each
   statistic is scoped to one set.

## Policy constraints

Riot's TFT policy (documented, [TFT docs](https://developer.riotgames.com/docs/tft))
and the general policies, applied to this feature:

| Rule | Consequence here |
| --- | --- |
| No real-time information during a game, no tracking of opponents' boards, no prediction of plays | Completed matches only; `spectator-tft-v5` is never called |
| "Products cannot display win rates for Legends and Legend-based Augments" | No augment data is shown or stored. If a payload turns out to carry augments, they are dropped at the boundary until the owner decides otherwise |
| No alternatives to the official ranking (MMR or ELO calculators) | No performance score or rating. Average placement, top-four rate and win rate are plain counts |
| Products should increase, not decrease, the diversity of decisions; post-game analysis is encouraged | Statistics describe the viewed player's own games. No "best composition" advice |
| A player or lobby's most played units, traits or augments may not be shown during gameplay | The page is a post-game profile; it has no overlay and no live mode |
| Products may not identify or analyze players the game deliberately hides | Lobby members are shown only as the match payload names them, and no profile is built for a player nobody searched for |
| A product must be registered and its description kept current | **Owner action:** the product's entry in Riot's Developer Portal must mention TFT before the feature runs in production |
| Personal keys are for the developer or a small private community; a public product showing a player's own statistics needs a production key and Riot Sign On | Unchanged from [`public-release.md`](public-release.md): the private installation stays within the personal-key use |

Two announced changes make TFT access less certain than League's (Riot DevRel
update, December 2026): Riot will change which endpoints Development and
Personal keys may call during 2027, and it is rewriting its policy pages. The
design therefore keeps TFT switchable by itself (see [Jobs](#jobs)).

## Backend architecture

### Identity, tracking and platform

- **One PUUID for both games (observed):** a PUUID read from `tft-league-v1`
  was accepted by SUMMONER-V4 and returned the same profile. `core.players`
  stays the single player table, and the stored PUUID rule is unchanged
  ([`riot-api.md`](riot-api.md#puuids-are-bound-to-the-developer-account)).
- **One key.** The single `core.riot_api_keys` row serves TFT. A separate TFT
  key would issue different PUUIDs and break the shared identity; it is out of
  scope.
- **Tracking has no game dimension.** A tracked player is synced for League
  and for TFT; untracking stops both. A player who never plays TFT costs two
  requests per run (owner decision D3).
- **Profile data is shared.** Riot ID, icon and level stay with the Player
  Updater.
- **Platform:** TFT calls use `core.players.platform`; the league route
  answered on the player's League platform (observed). A match id is expected
  to carry its platform as a prefix, as League's does, so a mismatch would be
  visible. If one is ever seen, ACCOUNT-V1's `region/by-game/tft` route is the
  documented resolver.

### Feature boundary

A new backend feature `app/features/tft/` owns the TFT models, ingestion,
read services and routes. The TFT endpoint paths, typed client methods and
DTOs join `app/core/riot_api/`, where transport, retries, the limiter and
credential recording are reused as they are. The limiter keys a method window
by its normalized path, so `/tft/...` routes get their own method windows with
no change to the limiter. **No rate-limit code changes.**

### Riot client rules

- DTOs are written from captured payloads, not from the reference alone.
  Required: `match_id`, `queue_id`, `tft_set_number`, `game_datetime` and each
  participant's `puuid` and `placement`. Everything else is optional with a
  neutral default, and unknown fields are ignored, as in the League DTOs.
- League entries are parsed one by one. An entry of a ladder the product does
  not store is skipped when it does not validate, exactly as the League client
  treats foreign ladders today; a malformed `RANKED_TFT` entry fails the call.
- The existing match-list method stays League-only. It rejects queue ids
  outside `QueueType` on purpose.

### Jobs

**One new regular writer, `TFT_FETCHER`,** with its own configuration row,
schedule and switch (owner decision D4). Per tracked player, in the Match
Fetcher's order so that per-match LP can be added later without reordering:

1. List match ids from the first supported set's start, page by page.
2. For each id that is neither stored nor skipped: fetch the match, then store
   it with its eight participants (queue `1100` or `1090`, supported set) or
   record it as skipped. A match older than the first supported set ends the
   paging.
3. Fetch the league entries and write a `RANKED_TFT` snapshot only when it
   changed.
4. Advance the TFT freshness timestamps only after a clean pass
   ([`database.md`](database.md#freshness-timestamps-advance-only-on-clean-success)).

It inherits the writers' contracts unchanged: success with warnings,
`RATE_LIMITED`, the maintenance interlock, the ownership check per player, and
no gameplay write from a test run ([`jobs.md`](jobs.md)).

| Topic | Rule |
| --- | --- |
| Why not extend the Match Fetcher | Its freshness timestamps and its "covering run" would then depend on a second game: a TFT fault would hold back League freshness, and TFT could not be switched off alone |
| TFT access refused | Since LGA-110 a `403` with a valid key is a `ForbiddenError`, never a rejected key. A `403` on the league or id-list route means the key may not call TFT: the run ends `FAILED` with a stable TFT-access code after the first such answer instead of repeating it per player. A `403` on one match is a warning on that match |
| Schedule | One hour by default, like the Match Fetcher, and offset from it |
| Concurrency | Each job owns its client, and clients do not share rate windows ([`riot-api.md`](riot-api.md#3-rate-limiting)). A TFT run next to a League run can meet `429`; the client's existing `Retry-After` handling absorbs it. If measured `429`s matter, the fix is sequencing the jobs, not a limiter change |
| Player update | The Update control on the TFT page runs the TFT fetcher and then the Player Updater for that one PUUID, through the existing `jobs.player_sync_runs` run with a scope; League's Update stays as it is. One active run per PUUID remains the rule, with the same status codes |
| Couplings to change together | The native enum `jobs.job_type_enum` (rebuilt by a revision, see [Migration strategy](#migration-strategy)), the job registries, the maintenance lists `RIOT_WRITER_JOB_TYPES` and `RIOT_WRITER_TABLES`, the cleanse command's table list, and the frontend's job-type enum, which rejects an unknown type and would break the Jobs page |

## Database

### Reuse versus separation

| Option | Verdict | Why |
| --- | --- | --- |
| A. TFT rows in `core.matches` and `core.match_participants` with a game column | **Rejected** | A TFT participant shares almost no column with a League one (placement, units and traits against team, lane, K/D/A and items), the team and lane CHECKs would have to be loosened, and the match reads apply no queue filter when none is passed, so TFT rows would surface in League pages |
| B. `tft_`-prefixed tables in `core` | Workable | No new schema, but the boundary is a naming habit, and `core` already mixes gameplay, analyses and credentials |
| C. A PostgreSQL schema `tft` | **Chosen** (D2) | A boundary the database enforces by name: a League query cannot reach a TFT table by accident, the cleanse and interlock lists are easy to audit, and the feature can be removed as a whole. Whole-database backups and the restore rehearsal cover it with no configuration |
| TFT ranks in `core.player_leagues` | **Rejected** | Its key is (`puuid`, `created_at`) with no queue, its CHECK lists League's two ladders, and League's per-match LP evidence is derived from the snapshots around a match. A second game there would make that logic depend on every reader naming its queue |

Shared on purpose: `core.players` (identity), `auth.user_tracked_players`
(tracking), `auth.user_settings.current_player_puuid` (the current player),
`jobs.*` (runs) and the Riot key.

### Tables

| Table | Key | Holds | Notes |
| --- | --- | --- | --- |
| `tft.matches` | `match_id` | Platform, queue id, set number and core name, game type, game time and creation time, length, version string, end-of-game result, data version | Only stored queues and supported sets. The platform CHECK renders from the `Platform` enum like `core.matches` |
| `tft.match_participants` | (`match_id`, `puuid`) | Riot ID as played, placement (CHECK 1 to 8), level, last round, gold left, players eliminated, damage to players, time eliminated, Riot's `win` flag, tactician ids, `traits` and `units` | All eight players of a stored match. Foreign key to the match only (below). Index on `puuid` |
| `tft.player_leagues` | (`puuid`, `queue_type`, `created_at`) | Tier, division, LP, `wins`, `losses` | Immutable snapshots, written when the rank state changed. CHECKs from the shared `Tier` and `Division` enums; `queue_type` limited to `RANKED_TFT`. Cascades from `core.players` |
| `tft.player_states` | `puuid` | `league_synced_at`, `match_synced_at` | TFT freshness, kept off `core.players` so no League table changes. Cascades from `core.players` |
| `tft.skipped_matches` | `match_id` | Queue id, set number, game time, reason (`unsupported_queue`, `older_set`) | The inspection ledger: no participant data. Deleting a row costs one repeated detail request, nothing else. When a queue joins the allowlist, its rows are the backfill list |

Decisions inside the tables:

- **Participants carry no foreign key to `core.players` in the first release.**
  League creates a skeleton player row for every match participant through its
  identity-fallback policy (`backend/app/features/players/identity.py`), which
  makes all ten players searchable and selectable. The same for TFT would add
  up to seven strangers per match to `core.players`, with the placeholder icon
  and level because a TFT participant carries neither, and would offer them in
  the sidebar search, all for a lobby view the first release does not have
  (D7). The participant row keeps the Riot ID as played instead, and the viewed
  player's history is found by PUUID. The choice is reversible in one direction
  only: skeleton rows and the foreign key can be created later from the stored
  participants in SQL, while rows once mixed into `core.players` cannot be told
  apart again.
- **`units` and `traits` are typed JSONB lists on the participant row,** in
  the product's normalized shape, not Riot's raw JSON. Every first-release read
  is "one player's rows", at most a few thousand per set, which
  `jsonb_array_elements` aggregates without an index. Child tables would add
  roughly 170 rows per match for no current query; because the lists are
  complete, a later revision can derive child tables in SQL without asking
  Riot again. Absence follows the existing rule: SQL `NULL`, never JSON `null`.
- **All eight participants are stored from the first day,** although the first
  release shows only the viewed player's line (D7). The request is paid either
  way, the lobby view then needs no refetch, and a lobby member who is tracked
  later already has those matches.
- **Placement is the authority for results.** `win` is stored as evidence;
  "win" in the product means placement 1 and "top four" means placement 1 to 4.
- **Timestamps are `timestamptz`,** converted at ingestion. The unit of
  `game_datetime` (expected: epoch milliseconds) is confirmed by the fixtures.

### Migration strategy

- **One transaction.** `backend/scripts/migrate.py` applies every pending
  revision on one connection and commits once, so a failed migration leaves
  the schema where it was. `ALTER TYPE ... ADD VALUE` therefore cannot add the
  job type: PostgreSQL refuses a new enum value in the transaction that added
  it ("unsafe use of new value", checked on PostgreSQL 18), and the job's
  configuration row needs it in that same transaction, however the work is
  split into revisions.
- **The job type is added by rebuilding `jobs.job_type_enum`,** as revision
  `20260816_0013` did to narrow it: rename the type aside, create it with the
  new label, cast `jobs.job_configurations.job_type` across and drop the old
  type. Every label of a type created in the transaction is usable in it.
- The reviewed revisions then add `CREATE SCHEMA tft`, the tables, the `scope`
  column on `jobs.player_sync_runs` and the job's configuration row. They are
  applied through `migrate.py`, and `backend/alembic/expected-head.txt` names
  the new head.
- No gameplay table is rewritten and no stored row changes. The one existing
  object that changes is the type of `jobs.job_configurations.job_type`, a
  two-row table; the new type holds every old label, so the cast cannot fail on
  stored rows.
- The downgrade refuses while `tft` tables hold rows, as the ME1 downgrade does
  for its data. Otherwise it drops the additions, deletes the job's
  configuration row and rebuilds the type without the label.
- The new model module joins `app/model_registry.py`; `docs/database.md` gains
  the invariants above.
- **The pull request waits for the owner's approval before its merge:** it
  adds Alembic revisions
  ([flow: Publication](ai-development-flow.md#publication)).

### Set and patch semantics

- A stored match keeps its set number, set core name and full version string.
  Statistics and the match list are always scoped to **one set**: the newest
  set the player has stored matches in, unless a request names another.
- The first supported set is an explicit constant with a start-time bound on
  every id page, like League's season boundary
  ([`riot-api.md`](riot-api.md#5-queues-validation-and-the-season-boundary)),
  so older sets are never mixed in silently.
- Ranked TFT resets with a set. The rank history is a time series; a set
  boundary shows as a drop, and marking it is a later refinement.
- No patch-level statistics in the first release. The patch label of a match
  comes from its version string once the fixtures show its format.

### Volume and retention

Estimated, to be measured on captured payloads: a stored match is one row plus
eight participant rows of roughly 2 to 3 KB each, about 20 KB before
PostgreSQL's compression. A very active player finishes about 1,200 games per
set, so ten such players add about 240 MB per set at worst. Nothing is deleted
automatically in the first release; pruning old sets is a later owner decision,
and the ledger can be truncated at any time.

## API contract

All routes sit under `/api/v1/tft`, require a signed-in user, read any stored
player like the League routes, and **never call Riot**. Responses are typed
product shapes in the existing envelope; Riot's raw JSON never reaches the
browser. Ids are passed through as opaque strings for the static lookup.

```ts
type TftQueue = "ranked" | "normal" | "all"; // 1100, 1090, both; default "ranked"

// GET /tft/players/{puuid}/summary
interface TftSummary {
  league: TftLeague | null; // latest RANKED_TFT snapshot; null = unranked or never synced
  leagueSyncedAt: string | null;
  matchSyncedAt: string | null;
}
interface TftLeague {
  tier: Tier;
  division: Division | null;
  leaguePoints: number;
  rankedGames: number; // wins + losses of the entry; neither number alone is exposed
  observedAt: string;
}

// GET /tft/players/{puuid}/league-history
interface TftLeagueHistory {
  points: { observedAt: string; tier: Tier; division: Division | null; leaguePoints: number }[];
}

// GET /tft/players/{puuid}/stats?queue=&set=
interface TftStats {
  setNumber: number | null; // null when no match is stored
  games: number;
  averagePlacement: number | null;
  topFourRate: number | null; // placements 1-4 / games
  winRate: number | null; // placement 1 / games
  placementCounts: [number, number, number, number, number, number, number, number];
  recentPlacements: { matchId: string; placement: number; queueId: 1090 | 1100; playedAt: string }[]; // newest first, at most 20
}

// GET /tft/players/{puuid}/traits?queue=&set=   and   .../units?queue=&set=
interface TftTraitStat { traitId: string; games: number; averagePlacement: number; topFourRate: number }
interface TftUnitStat {
  characterId: string;
  games: number;
  averagePlacement: number;
  topFourRate: number;
  averageStars: number;
  topItemIds: string[]; // at most three, most frequent first
}

// GET /tft/players/{puuid}/matches?queue=&set=&start=&count=
interface TftMatchRow {
  matchId: string;
  queueId: 1090 | 1100;
  setNumber: number;
  playedAt: string;
  gameLengthSeconds: number | null;
  placement: number; // 1-8
  level: number | null;
  lastRound: number | null;
  playersEliminated: number | null;
  damageToPlayers: number | null;
  traits: { traitId: string; units: number; style: 1 | 2 | 3 | 4; tier: number; tierTotal: number }[]; // active only
  units: { characterId: string; stars: number; itemIds: string[] }[];
}
```

Counting rules:

- A trait counts for a match when it is active (`tier_current > 0`).
- A unit counts once per match, at its highest star level, however many copies
  were on the board.
- The match list filters before it counts and pages, like League's Match
  History.
- The player update reuses the players routes: the start request names the
  scope, and the run is polled as today.

## Product structure

### Options

| | A1: one page | A2: two pages | B: application mode |
| --- | --- | --- | --- |
| Navigation | One sidebar item, "Teamfight Tactics", last in the main list | Two items, "TFT Overview" and "TFT Match History" | The brand at the top left switches the whole application between League and "Teamfight Analysis"; the sidebar lists that game's pages |
| Routes | `/tft` | `/tft`, `/tft/match-history` | The same routes behind a mode |
| Cost | Smallest: one route, the existing sidebar, the existing quick navigation | Two routes and two more sidebar items for one feature | A mode concept in the sidebar, the player context, the home page, the brand and the tests, built before TFT has enough pages to need it |
| Risk | The page gets long | The sidebar fills with one game's pages | A second brand for a feature that may stay small; the gold accents are hard-coded per component, so a per-game look is its own project |
| Fits when | TFT is a profile and a match list | TFT's match list outgrows a card | TFT has three or more pages of its own |

### Decision: staged (D5)

1. **Now, A1.** One item, one page. Seven cards with the existing right-edge
   quick navigation (`SectionQuickNavigation`, LGA-70) and no new navigation
   pattern, as the owner asked on the ticket. The application stays "League
   Analysis".
2. **If the match list outgrows its card** (search, lobby detail, page sizes),
   it moves to `/tft/match-history`: A2, a route move with no data change.
3. **Only when TFT has three or more pages** is the mode switch worth its
   cost. Routes under `/tft` and query keys with a `tft` prefix keep that step
   a navigation change, not a rewrite.

### Page behavior

- `/tft` is a player-centric route like Player Overview: `?puuid=` is the
  tab's authority, the saved current player is the default, and the sidebar
  search and the Tracked Players dialog work unchanged. Switching the player
  on `/tft` stays on `/tft` and starts no Riot sync.
- One queue control in the page header, **Ranked, Normal, All**, default
  Ranked, kept in the URL. It scopes every card except the two rank cards.
- The header names the set the numbers belong to ("Set 19").
- The quick navigation lists the seven cards and is hidden on phones, as it is
  today on every page.
- No card settings in the first release. If a card becomes configurable, its
  id takes the `tft.` namespace in the existing catalogue
  ([`card-configuration.md`](card-configuration.md)).

### Wireframes

Proportions are indicative; the names and numbers are invented.

```text
┌ Sidebar ──────────────┐ ┌ Teamfight Tactics · Set 19 ────────── [ Ranked | Normal | All ] ┐
│ [logo]                │ ├──────────────────────────────┬──────────────────────────────────┤
│ [search]  ★ Name#TAG  │ │ Player Summary               │ Recent Placements                │
│ Home                  │ │ [icon] Name#TAG · level 412  │ 1 4 2 6 3 1 5 8 2 4 …            │
│ Player Overview       │ │ [emblem] Gold II · 45 LP     │ avg 3.9 · top four 60% · wins 3  │
│ Match History         │ │ 84 ranked games    [Update]  │ last 20 games                    │
│ Rank Manipulation     │ ├──────────────────────────────┴──────────────────────────────────┤
│ Matchmaking Analysis  │ │ Placement Statistics   games · avg · top four · win   ▁▃▅▇▆▄▂▁  │
│ ▌Teamfight Tactics    │ ├─────────────────────────────────────────────────────────────────┤
│                       │ │ Rank History           LP over time                             │
│ user · Jobs ·         │ ├──────────────────────────────┬──────────────────────────────────┤
│ Settings · Sign Out   │ │ Traits                       │ Units                            │
└───────────────────────┘ ├──────────────────────────────┴──────────────────────────────────┤
                          │ Match History                                   ‹ 1 2 3 … ›     │
                          │ 2 Ranked · 2d · 34:10 · L9   [traits]   [units ★★ + items]      │
                          │ 6 Normal · 2d · 27:45 · L8   [traits]   [units ★  + items]      │
                          └─────────────────────────────────────────────────────────────────┘
```

On a phone (390 px) every card is full width, a match row stacks into
placement and meta, traits, then units, and the unit tiles wrap. Nothing
scrolls sideways, the rule the existing mobile specs enforce.

### Terminology (D8)

| Term | Use | Not |
| --- | --- | --- |
| Teamfight Tactics | Page title and sidebar item | "TFT Profile", "Teamfight Analysis" (reserved for a later mode) |
| TFT | Tight spaces: job name, filters, table headers | "Tft" |
| Ranked, Normal | The two queues | Riot's uppercase `RANKED`, `NORMAL` |
| Placement, Average placement | The result of a game | "Rank" (that is the ladder) |
| Win, Win rate | Placement 1 only | Top four counted as a win |
| Top four, Top-four rate | Placement 1 to 4 | |
| Units | The pieces on the board | "Champions" |
| Traits | The shared bonuses of units | "Synergies" |
| Stars | A unit's `tier` | "Tier" (that is the ladder tier) |
| Set 19, Patch | The content cycle and its update | "Season" |
| Tactician | The avatar (stored, not shown yet) | "Little Legend" |

## First-release card catalog

| # | Card | Shows | Source | Queue control |
| --- | --- | --- | --- | --- |
| 1 | **Player Summary** | Riot ID, icon, level; rank emblem, tier, division and LP; ranked games; last update; the Update control | `core.players`, latest `tft.player_leagues` row, `tft.player_states` | Always the ranked ladder |
| 2 | **Recent Placements** | The last 20 games as placement chips, with their average, top-four rate and wins | Stored matches | Yes |
| 3 | **Placement Statistics** | Games, average placement, top-four rate, win rate and the distribution over places 1 to 8 for the set | Stored matches | Yes |
| 4 | **Rank History** | LP over time from the stored snapshots, starting with the first update made here | `tft.player_leagues` | Always the ranked ladder |
| 5 | **Traits** | Most played active traits: games, average placement, top-four rate | Stored matches | Yes |
| 6 | **Units** | Most played units: games, average placement, top-four rate, average stars, most frequent items | Stored matches | Yes |
| 7 | **Match History** | One row per game: placement, queue, age, length, level, active traits, units with stars and items; numbered pages | Stored matches | Yes |

### Left out of the first release

| Idea | Why not now |
| --- | --- |
| Augments | Not in the documented payload, and Riot restricts augment statistics |
| Lobby detail (all eight players of a game) | Stored from the first day; the view waits for the expandable-row pattern LGA-31 builds for League |
| LP change per match | Possible later by the Match Fetcher's snapshot method; needs its own evidence rules |
| Named compositions ("the comp you played") | A heuristic over traits and units, and close to advice. Traits and units are shown separately |
| Double Up | Teams, shared placements and its own ladder: a separate design |
| A set selector and previous sets | One set is stored at launch; the selector arrives with the second |
| Tactician, arena and round-by-round data | Decorative, a 2,061-entry catalogue, or absent from the payload |
| Leaderboards, live games | Not planned; live games are outside the policy boundary |

## States

| State | Behavior |
| --- | --- |
| Loading | Card skeletons, as on Player Overview |
| No player selected | The existing "Select a player" state |
| Never synced for TFT | "No Teamfight Tactics data yet" with the Update control |
| Synced, no games in the filter | "No Ranked games in Set 19" (or Normal); other cards stay |
| Unranked | The Provisional emblem and "Unranked"; Rank History explains that it starts with the first update |
| Stale | The summary shows the last update time; nothing refetches by itself, as in League |
| Riot key missing or rejected | The existing banner; stored data still renders |
| TFT access refused for the key | Stored data renders with its last update time; the Jobs page shows the failed run and its reason |
| Static data unavailable or id unknown | Neutral tiles with readable names; numbers are unaffected |

Accessibility follows the existing pages: a placement is text, not only a
color; every icon has its name as alternative text; the tables keep their
semantics; the route joins the axe, layout and mobile browser specs.

## Testing and fixtures

### Fixtures first

No TFT payload exists in the repository, none could be observed here, and the
repository has no capture procedure ([`riot-api.md`](riot-api.md) only says to
capture fresh fixtures). The first implementation step is therefore a
documented, repeatable capture:

- **What:** an id list; matches of queues `1100` and `1090`, and one of a
  skipped queue (`1160`); league entries of a ranked and of an unranked player;
  the rate-limit headers of each route.
- **How:** a local command that reads the stored key without printing it,
  calls the named routes for one Riot ID, replaces every PUUID, Riot ID, match
  id and league id with synthetic values and keeps the contract keys and the
  static ids, the convention of `riot_contracts_2026_08_08.json`.
- **Where it can run:** wherever a Riot key reaches a regional host: on the
  owner's machine, or in a cloud session he pastes a development key into
  ([flow: Run location](ai-development-flow.md#run-location)). The regional
  host is reachable from a cloud session and answers `401` without a key.
- **It answers the open points:** the set number and core name of a Set 19
  match, whether payload ids equal Data Dragon ids, the unit of
  `game_datetime`, the format of `game_version`, the values of
  `endOfGameResult` and `tft_game_type`, the maximum `count`, whether an
  `augments` or a partner field exists, what `wins` counts (compared with the
  stored placements), and the `tft-match-v1` method limits.

### Test layers

| Layer | Covers |
| --- | --- |
| Riot boundary (offline, fixtures) | DTO strictness, optional fields, foreign and malformed league entries, the id-list parameters |
| Ingestion | Store against skip, the ledger, the set boundary, idempotent reruns, eight participants or none, freshness only after a clean pass |
| Job | Success with warnings, the TFT-access failure, rate limiting, the maintenance interlock, the targeted one-player run and its scope |
| Integration (PostgreSQL) | The revisions applied from the previous head on an isolated database, the CHECKs, the JSONB absence rule, the aggregate queries |
| API | Each route's shapes, the queue and set filters, paging, unknown player |
| Frontend unit | Every card in loading, empty, error and filled states; the static lookup and its fallback |
| Browser | `/tft` in the populated-route harness (axe, layout, phone), the quick navigation, the queue control in the URL, the offline static path |
| League regression | The existing suites unchanged; one test that a stored TFT match appears in no League read |

## Compatibility

- League's tables, reads, queue allowlist, DTOs and limiter are untouched;
  `core.players` gains no column.
- The Jobs page gains a third job; the Player Card's Update keeps its meaning.
- The License and Privacy Policy pages name League of Legends as the data
  source and must name Teamfight Tactics too. The Riot notice on the License
  page already covers every Riot property.
- The cleanse command and the maintenance interlock must list the new tables
  and the new job, or a local cleanse would leave TFT rows behind.
- Production: the revisions run in the normal deploy, in its one migration
  transaction, and backups need no change.

## Implementation order

| Step | Content | Kind |
| --- | --- | --- |
| 1 | Capture procedure and sanitized TFT fixtures; this document's unverified points settled | AI-only; needs the key and a regional host |
| 2 | Backend: client routes and DTOs, the `tft` schema and revisions, ingestion, the job, the update scope, the read API, tests, the three topic documents | AI-only except the Jobs page's third card; waits for the owner before its merge (Alembic) |
| 3 | Frontend: the page, the sidebar item, seven cards, the static lookup, legal copy, tests and browser specs | Visual |
| Later | Lobby detail, per-match LP, Double Up, previous sets, card settings | Separate tickets, each its own decision |

Step 2 can merge before step 3: the job then gathers data before the page
exists, and the first look at the page shows real history.

## Risks

| Risk | Mitigation |
| --- | --- |
| The match contract is documented, not observed | Fixtures before code; DTOs written from them |
| Payload ids may not match Data Dragon ids under the new client | The fallback tile; settled by the fixtures before the frontend starts |
| Riot changes what Personal keys may call in 2027 | TFT is one job with its own switch; a refused route fails that run only and never the key; stored data keeps rendering |
| No queue filter | The ledger: one request per game, once |
| Two writers on one key at the same time | Existing `429` handling, offset schedules, sequencing as the next step |
| `wins` and `losses` mean something other than documented | Never shown separately; statistics come from matches |
| A set change every four months | The two-step rollover procedure; statistics scoped per set |
| Storage growth | Measured at capture; pruning old sets is a later decision |
| Riot rewrites its policy pages | Policy review dated here; re-read before the frontend ticket ships |
| Scope creep into a second product | The staged navigation: the mode switch has an explicit trigger |

## Owner decisions

The owner reviewed the Riot findings, the data model, the navigation options
and the card set on 2026-12-23 and accepted every recommendation. A later change
to one of these is a new owner decision, recorded here.

| ID | Question | Decision | Not chosen |
| --- | --- | --- | --- |
| D1 | Scope of the first release | Ranked (`1100`) and Normal (`1090`), Set 19 onward, the `RANKED_TFT` ladder only | Double Up now; backfilling older sets |
| D2 | Where TFT data lives | A new PostgreSQL schema `tft`; identity, tracking and jobs shared | `tft_` tables in `core`; TFT rows in the League tables |
| D3 | Who is synced | Every tracked player, at two requests per run when idle | A TFT switch per tracked player |
| D4 | Job model | One new job, `TFT_FETCHER`, with its own schedule and switch; the TFT page's Update runs the TFT scope | Extending the Match Fetcher; one Update for both games |
| D5 | Navigation | One sidebar item and one page now; the mode switch only when TFT has three or more pages | Two sidebar items now; the mode switch now |
| D6 | First-release cards | The seven cards above | Fewer (drop Rank History or Units); more (anything from the left-out list) |
| D7 | Match History depth | The viewed player's line; all eight participants stored for a later lobby view | The lobby view in the first release; storing the viewed player only |
| D8 | Terminology | The table above: "Teamfight Tactics", win is first place, top four separate, units, traits, stars, set | "TFT Profile"; top four as a win |
| D9 | Static data | Loaded from Data Dragon at runtime with a fallback tile; one recorded version per finished set | Vendored per set; stored in PostgreSQL |

Two things stay with the owner and were not part of the approval:

1. Update the product's description in Riot's Developer Portal to mention
   Teamfight Tactics before the feature runs in production.
2. Provide the Riot key for the fixture capture: it runs on his machine, or
   in a cloud session he pastes a development key into.

## Guidance for the follow-on tickets

LGA-61 is refined from this document. The split follows
[Implementation order](#implementation-order): a capture ticket that blocks the
rest, LGA-61 as the backend ticket, and a frontend ticket blocked by it.

**Capture**

- Add the capture command and its procedure to
  [`riot-api.md`](riot-api.md); commit only sanitized fixtures.
- Update this document: every "unverified" becomes "observed" with its date,
  and a finding that changes a decision goes back to the owner.

**Backend (LGA-61)**

- Write the DTOs from the fixtures; keep the League match-list method
  League-only.
- Add the job type by rebuilding `jobs.job_type_enum`, never with
  `ALTER TYPE ... ADD VALUE` ([Migration strategy](#migration-strategy)), and
  add the tables and the job to both maintenance lists and to the cleanse
  command in the same pull request, together with the frontend's job-type
  enum.
- Take the writer locks after the Riot calls, as every writer does (LGA-127).
- Prove with a test that no League read returns a TFT match, and that a `403`
  on a TFT route never changes the key's health.
- Decide the seeded state of the job (recommended: inactive until the first
  manual run has been checked on the Jobs page).
- Record the invariants in [`database.md`](database.md),
  [`riot-api.md`](riot-api.md) and [`jobs.md`](jobs.md); measure the stored
  size of one match and correct the estimate here.

**Frontend**

- Add `/tft` to the player-centric routes and to the sidebar; keep `?puuid=`
  and the queue control in the URL.
- Build the cards from the existing primitives (`PageSections`, `Card`,
  `SectionQuickNavigation`, recharts for the two charts); no new dependency is
  expected.
- Every query key carries the exact PUUID and a `tft` prefix.
- Add the route to the populated-route harness so the axe, layout and phone
  specs cover it, and give the static loader its offline path.
- Add Teamfight Tactics to the License and Privacy Policy copy.
