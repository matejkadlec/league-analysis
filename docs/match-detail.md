# Extended Match Detail: Contract and UX (LGA-29)

> **Status:** Owner-approved LGA-29 contract (2026-12-23), except one point that
> waits for the owner's confirmation: the rank badge outside Solo/Duo games
> (D4a). Nothing in this document is implemented yet. The owner's choices are
> recorded under [Owner decisions](#owner-decisions).
>
> **Authority:** This document is the first-release contract for the expandable
> match detail. It does not change runtime behavior by itself: LGA-30 owns the
> API and data model, LGA-31 owns the interface. Code and tests become the
> mechanical authority when those tickets land.

## Goal and boundaries

Match History shows one row per match. The row answers "what happened to the
viewed player"; it cannot answer "how did the game go" or "who carried". The
extended detail opens a match in place and shows all ten players, their builds
and the objective course, without leaving the list.

- The first release reads only what PostgreSQL already holds. It adds no
  migration, calls Riot for no page view and changes no rate limiting.
- The collapsed row stays as it is today, with one added control.
- The detail is a typed product response. The stored Riot JSON blobs (`runes`,
  `advanced_stats`) and Riot's raw labels never reach the browser.
- Supported queues are the product's own: Ranked Solo/Duo (420), Ranked Flex
  (440), Swiftplay (480), Normal Draft (400), ARAM (450) and ARAM: Mayhem
  (2400). Arena is not synced and is out of scope.
- Only matches from season 2026 on are synced (game major 16 and later), so
  "old data" here means rows written by earlier versions of this application,
  not old seasons.

## What Match History shows today

The list endpoint `GET /api/v1/matches/player/{puuid}/detailed` returns, per
match, the match metadata, the viewed player's line (champion, level, position,
K/D/A, KDA, CS, vision score, damage to champions, summoner spells, keystone and
the two rune trees), the lane opponent's same line, the LP change, both team
compositions (champion, position, Riot ID) and both teams' totals (kills,
deaths, assists, turrets, inhibitors, dragons, barons, Rift Heralds, Voidgrubs).

The row renders all of it except the LP change, which the owner removed from the
row. At 1920×1080 the row is one line with about 20 px of slack; from 1366 px
down it wraps, and below 1024 px each match is a stacked card (about 440 px tall
at 390 px wide).

## Data inventory

Three tiers decide what a field costs.

- **Tier A: stored and ready.** In PostgreSQL today. No migration, no Riot call.
- **Tier B: fetched but discarded.** Riot already sends it in the two responses
  every synced match pays for (the match and its timeline), but ingestion drops
  it. Showing it needs new persistence, an ingestion change and, for matches
  already stored, one Riot call per match to backfill.
- **Tier C: needs extra Riot calls.** Not part of the match or timeline
  responses at all.

### Tier A: stored and ready

| Source | Data | Notes |
| --- | --- | --- |
| `core.matches` | Queue, map, mode, patch, start and end time, duration, `early_surrender`, `surrender` | `game_start_timestamp_source` marks legacy rows whose start time is the creation time |
| `core.match_participants` | Riot ID, profile icon, summoner level, team, position | Position is NULL in ARAM |
| | Champion, level, transform | |
| | Win, remake | |
| | Kills, deaths, assists, KDA, kill participation, solo kills, largest multi-kill, largest killing spree, first blood, first tower, time spent dead | Kill participation, solo kills, share of team damage, gold per minute and vision score per minute are copied from Riot's `challenges`; a missing key is stored as `0`, not NULL |
| | Damage to champions (total, physical, magic, true), share of team damage, damage to objectives and turrets | |
| | Damage taken (total, physical, magic, true), self-mitigated damage | |
| | Healing (all healing, healing on teammates), shielding on teammates | The column names mislead: `total_self_healing` holds Riot's `totalHeal` (all healing the champion did), `total_healing` holds `totalHealsOnTeammates`. No self-healing figure is stored |
| | Vision score and per minute, wards placed and killed, control wards placed and bought | |
| | Lane minions, neutral minions, gold earned and spent, gold per minute | |
| | Final items (six slots), trinket, role-bound item, counts of items and consumables bought | Final inventory only, no order |
| | Summoner spells and their cast counts | |
| | Turret and inhibitor takedowns, objectives stolen, epic monster steals | |
| | `runes` (JSONB): both trees, keystone, three primary and two secondary runes, three stat shards | Full rune page; the list flattens it to keystone and trees |
| | `advanced_stats` (JSONB): Riot's `challenges` object, about 147 keys | Per-key availability varies by patch and mode; Riot documents none of them |
| | LP change with its evidence | Tracked players only |
| `core.match_timelines` | Per team: turrets, inhibitors, dragons, Rift Heralds, barons, Voidgrubs, Atakhan, other epic monsters | One row per participant; a match may have none |
| | `objective_events` (JSONB): time, objective kind, kill or assist, lane, dragon subtype | Buildings and epic monsters only. An objective no player is credited with (a turret that falls to minions) is counted in the team totals but has no event |
| `core.player_leagues` | Solo/Duo rank snapshots (tier, division, LP, wins, losses, time) | Tracked players, plus participants Matchmaking Analysis has looked up. Only the Solo/Duo entry is ever stored; no Flex snapshot exists. A row is written when the rank state changes, not at every look-up, so an unchanged rank has one old row |

### Tier B: fetched from Riot but discarded today

| Data | Where Riot sends it | What it would enable |
| --- | --- | --- |
| Per-minute participant frames (gold, XP, level, CS, position) | Timeline `frames[].participantFrames` | Gold and XP graphs, lead at 10/15 minutes, CS over time |
| Champion kill events with positions | Timeline `CHAMPION_KILL` | Kill timeline, kill map, death review |
| Item purchase, sale and undo events | Timeline `ITEM_PURCHASED` and related | Build order, first-back analysis |
| Skill level-up events | Timeline `SKILL_LEVEL_UP` | Skill order |
| Ward placed and killed events | Timeline `WARD_PLACED`, `WARD_KILL` | Vision timeline |
| Bans, first-objective flags per team | Match `info.teams[]` | Draft view, "first dragon/tower/blood" badges |
| Other participant fields: double to penta kills, crowd-control time, champion experience, per-ability casts, pings, bounty level, jungle minions by side | Match `info.participants[]` | Extra scoreboard columns |
| ARAM: Mayhem augments | Match `info.participants[].playerAugment*` | Augment row in Mayhem games |

Timeline event keys are undocumented by Riot. Any tier B field needs fresh
captured fixtures before its DTO or storage is designed
([Riot API](riot-api.md)).

### Tier C: needs extra Riot calls

| Data | Riot API | Cost |
| --- | --- | --- |
| Rank of every participant | LEAGUE-V4 by PUUID | Up to nine calls per match against a development key (20 requests per second, 100 per two minutes) |
| Champion mastery of participants | CHAMPION-MASTERY-V4 | Up to ten calls per match |

## First release

**Tier A only** (owner decision D1). It already covers a complete scoreboard, both
builds, the lane matchup and the objective course, and it ships without a
migration, a backfill or a Riot call. Tier B is real value but each part is its
own storage design; it is listed under [Later phases](#later-phases-and-rejected-ideas).

### Collapsed row

Unchanged, except for one dedicated expand control.

- The champion icons in the row are already buttons that switch the viewed
  player, so the row itself cannot be the only way to expand. A chevron button
  sits at the end of the row.
- Clicking the row background also expands it, as a pointer shortcut. Buttons
  and links inside the row keep their own behavior.
- The control must not break the one-line fit at 1920×1080 (LGA-108): its width
  comes out of the row's existing slack and padding.
- On a phone the control is a full-width "Details" button at the bottom of the
  match card.

### Expanded detail

A panel under the row with four tabs. Scoreboard is the default.

| Tab | Shows | From |
| --- | --- | --- |
| **Scoreboard** | Two team tables. Team header: result, side, K/D/A, gold, objective counts. Per player: champion and level, summoner spells, keystone and secondary tree, Riot ID (a button that switches the viewed player), rank badge when stored, K/D/A and KDA, kill participation, damage to champions with a bar relative to the match maximum, damage taken, gold, CS and CS per minute, vision score, items and trinket | Participants, timelines, rank snapshots |
| **Matchup** | The viewed player against their lane opponent, stat by stat: combat, damage, economy, vision, and the laning numbers (CS at 10 minutes, largest CS and level lead, turret plates) | Participants, `advanced_stats` |
| **Builds** | Per player: the full rune page (keystone, three primary runes, two secondary runes, three stat shards) and final items, with names visible | Participants |
| **Objectives** | A time-ordered list of turrets, inhibitors and epic monsters by team, with lane and dragon type, and the totals | Timelines |

The scoreboard lists the viewed player's team first and marks the viewed player.

### What the first release leaves out

- Gold and XP graphs, build order, skill order, kill map, bans and
  first-objective badges (tier B).
- Ranks fetched on demand (tier C). A rank shows only when a snapshot is
  already stored.
- A composite performance score or MVP badge. No formula here would be
  defensible, and Riot's policy warns against building an alternative skill
  rating ([Public release](public-release.md)).
- The per-match LP change, in line with the owner's decision for the row.
- A shareable URL for an opened match.
- ARAM: Mayhem augments.

## First-release data contract

A new endpoint returns one match:

```text
GET /api/v1/matches/{match_id}/detail
```

- Signed-in users only, like the list. The response is the same for every
  viewer: it is scoped to the match, not to a player, so it caches per match.
- `404` when the match is not stored. The endpoint never calls Riot.
- The list endpoint and its response are unchanged.

```ts
type MatchDetailResponse = {
  contract_version: 1;
  match: MatchResponse;              // the list's match fields, unchanged
  teams: [TeamDetail, TeamDetail];   // blue (100) first, then red (200)
  participants: ParticipantDetail[]; // 0 to 10, by team, then position order
  objective_timeline: ObjectiveEvent[] | null; // null: no timeline stored
  availability: Availability;
};

type TeamDetail = {
  team_id: 100 | 200;
  win: boolean | null;               // null: no participant row left
  kills: number;
  deaths: number;
  assists: number;
  gold_earned: number;
  damage_to_champions: number;
  objectives: {                      // null: not known for this match
    turrets: number | null;
    inhibitors: number | null;
    dragons: number | null;
    barons: number | null;
    rift_heralds: number | null;
    voidgrubs: number | null;
    atakhan: number | null;
  };
};

type ParticipantDetail = {
  participant_id: number;            // Riot's 1 to 10
  team_id: 100 | 200;
  team_position: TeamPosition | null;
  puuid: string;
  game_name: string;
  tag_line: string;
  profile_icon: number | null;
  summoner_level: number | null;
  champion: { id: number; name: string; level: number };
  win: boolean;
  summoner_spells: [number, number];
  runes: RunePage | null;            // null: not stored or not parseable
  items: number[];                   // six slots, 0 is an empty slot
  trinket: number;
  role_bound_item: number | null;
  combat: {
    kills: number;
    deaths: number;
    assists: number;
    kda: number;
    kill_participation: number | null;
    solo_kills: number | null;
    largest_multi_kill: number;
    largest_killing_spree: number;
    first_blood_kill: boolean;
    time_spent_dead: number;         // seconds
  };
  damage: {
    to_champions: DamageSplit;
    team_damage_percentage: number | null;
    to_objectives: number;
    to_turrets: number;
    taken: DamageSplit;
    self_mitigated: number;
  };
  support: {
    total_healing: number;           // Riot totalHeal
    healing_on_teammates: number;    // Riot totalHealsOnTeammates
    shielding_on_teammates: number;
  };
  vision: {
    score: number;
    score_per_minute: number | null;
    wards_placed: number;
    wards_killed: number;
    control_wards_placed: number;
    control_wards_bought: number;
  };
  economy: {
    gold_earned: number;
    gold_spent: number;
    gold_per_minute: number | null;
    lane_minions: number;
    neutral_minions: number;
    total_cs: number;
  };
  takedowns: {
    turrets: number;
    inhibitors: number;
    objectives_stolen: number;
  };
  laning: Laning | null;             // null: no advanced stats, or no lanes
  lane_opponent_participant_id: number | null;
  rank: RankSnapshot | null;         // null: no snapshot close to the match
};

type DamageSplit = {
  total: number;
  physical: number;
  magic: number;
  true_damage: number;
};

type RunePage = {
  primary_style: number;
  sub_style: number;
  keystone: number;
  primary_runes: [number, number, number];
  secondary_runes: [number, number];
  stat_shards: [number, number, number]; // offense, flex, defense
};

type Laning = {                      // every field may be missing by itself
  cs_at_10: number | null;
  max_cs_advantage_on_lane_opponent: number | null;
  max_level_lead_on_lane_opponent: number | null;
  turret_plates_taken: number | null;
};

type RankSnapshot = {
  queue_type: "RANKED_SOLO_5x5";     // the only kind stored
  tier: string;
  division: string | null;           // null for Master and above
  league_points: number;
  captured_at: string;               // ISO 8601
};

type ObjectiveEvent = {
  timestamp_ms: number;
  team_id: 100 | 200;                // the team that took it
  kind:
    | "turret" | "inhibitor" | "dragon" | "rift_herald" | "baron"
    | "voidgrub" | "atakhan" | "other_epic_monster" | "other_building";
  lane: "top" | "mid" | "bot" | null;
  subtype: string | null;            // normalized: dragon element, turret tier
};

type Availability = {
  participants: "complete" | "partial";
  objectives: "timeline" | "participant_fallback" | "none";
  notes: AvailabilityNote[];         // stable codes; the interface owns the text
};

type AvailabilityNote =
  | "timeline_missing"
  | "participants_missing"
  | "legacy_start_time"
  | "runes_missing"
  | "advanced_stats_missing"
  | "objective_list_incomplete";
```

Rules that belong to the contract:

- The timeline rows hold an objective event once per credited player (the
  killer and the assists). The response carries each objective that at least one
  stored participant is credited with, once, attributed to the team that took
  it.
- The team totals are authoritative. The list can be shorter than the totals: a
  turret or inhibitor that falls to minions has no credited player and so no
  stored event, and a removed participant takes the events only they were
  credited with. When a team's list holds fewer objectives of a kind than its
  total, the response adds `objective_list_incomplete`, and the Objectives tab
  says that some objectives have no recorded time.
- `lane_opponent_participant_id` uses the same rule as the list's lane opponent,
  for every participant, so any two opposing laners can be compared.
- `rank` is the player's Solo/Duo rank in every queue, Ranked Flex included
  (pending owner confirmation, [D4a](#owner-decisions)): Solo/Duo snapshots are
  the only ones stored, and the read filters `queue_type = 'RANKED_SOLO_5x5'`.
  It uses the snapshot nearest the match start, inside the same ±14 day window
  Matchmaking Analysis uses. No snapshot in the window is `null`, never a
  guess. The interface labels the badge as a Solo/Duo rank, so it is not read
  as a Flex rank in a Flex game.
- A snapshot row exists per rank-state change, not per look-up, and the detail
  has no live fallback. With the ±14 day window, a player whose Solo/Duo rank
  has not changed for more than 14 days around the match therefore gets no
  badge, although a stored rank exists. That hits players who mostly play
  other queues. Whether an older unchanged snapshot may be shown is part of the
  pending D4a question.
- `division` is `null` for Master and above. The stored value there is `I`,
  which the response does not pass on.
- The `laning` fields come from Riot's undocumented `challenges` object. LGA-30
  checks each one against stored matches before exposing it, and drops any field
  whose values cannot be explained. Riot's "laning phase gold/XP advantage"
  keys are excluded for that reason.
- `support.total_healing` is read from the column `total_self_healing` and
  `support.healing_on_teammates` from the column `total_healing`: the response
  names say what Riot sent, not what the columns are called.
- `combat.kill_participation`, `combat.solo_kills`,
  `damage.team_damage_percentage`, `vision.score_per_minute` and
  `economy.gold_per_minute` are `null` when the participant's `advanced_stats`
  is NULL, empty or lacks the Riot key (`killParticipation`, `soloKills`,
  `teamDamagePercentage`, `visionScorePerMinute`, `goldPerMinute`). Their typed
  columns cannot tell: ingestion stores `0` for a missing key.
- Numbers are raw values. Formatting (thousands, percentages, durations) is the
  interface's job.
- A change that removes or re-types a field raises `contract_version`. Adding an
  optional field does not.

### Static data the interface needs

Items, the non-keystone runes and the stat shards have no helper in
`frontend/lib/core/riot/data-dragon.ts` yet. LGA-31 adds them there (Data
Dragon's `item.json` and `runesReforged.json`; the stat shards are a short fixed
list). An unknown item, rune or spell ID renders a neutral placeholder with
neither an icon nor a guessed name, so a new patch never shows a wrong label.

## Edge cases and missing data

| Case | Behavior |
| --- | --- |
| No timeline rows | `objective_timeline` is `null`. Team objective counts come from the participants where they can and are `null` where they cannot. The Objectives tab stays reachable and says that the timeline for this match is not stored |
| Fewer than ten participants (a player's rows are removed when their account is erased) | The stored participants are shown, `availability.participants` is `partial`, and a notice says how many players are missing. Team totals count only the players shown |
| No participants at all | The panel shows the match facts and one notice. No tabs |
| Remake | A "Remake" banner; Scoreboard only. Matchup, Builds and Objectives are hidden: a game that ended in the first minutes has nothing to compare |
| Surrender | A "Surrender" badge next to the result. Everything else as usual |
| ARAM and ARAM: Mayhem | No positions, no lane opponent, no Matchup tab, no laning numbers. Objectives show turrets and inhibitors only (LGA-151). Mayhem augments are not shown |
| Ranked Flex, Swiftplay and Normal Draft | As Ranked Solo/Duo. A rank badge shows the Solo/Duo snapshot when one is stored, labelled as a Solo/Duo rank |
| Objective list shorter than the totals | The totals stay as they are, the list shows what it has, and a line under it says that some objectives have no recorded time (`objective_list_incomplete`) |
| Runes missing or not parseable | `runes` is `null`: the Scoreboard shows empty rune slots and Builds says the rune page is unavailable for that player |
| Advanced stats missing, or missing a key | `laning` is `null`, and each of the five values copied from Riot's `challenges` is `null` when its key is absent (decided from `advanced_stats`, since the columns hold `0`). They render as a dash, never as zero |
| Legacy start time | The date shows as usual. `legacy_start_time` is available for a tooltip; no banner |
| Objective kinds the interface does not know, Atakhan on patches without it | A generic "Epic monster" or "Structure" label. A raw Riot string is never shown |
| Unknown item, rune or spell ID | Neutral placeholder (see above) |
| Match removed between the list and the expand | The endpoint returns `404`; the panel says the match is no longer available and offers to close |
| Request fails | An inline error with a Retry button. The rest of the list keeps working |

## Loading, payload and caching

| Topic | Decision | Why |
| --- | --- | --- |
| When to load | On the first expand of a match, one request for the whole detail | A page of rows stays as light as today; most rows are never opened |
| Prefetch | On hover or keyboard focus of the expand control | Removes most of the wait; costs one database read and no Riot call |
| Payload | About 15 KB of JSON per match (ten participants at roughly 1.2 KB, up to about 40 objective events). An estimate: LGA-30 measures it on real rows | Small enough to send whole, so tabs switch instantly |
| Not embedded in the list | A page of 25 would grow by about 375 KB, a page of 1000 by about 15 MB | The list offers page sizes up to 1000 |
| Not split per tab | Four requests instead of one, for 15 KB in total | More code and more waiting for no saving |
| Client cache | TanStack Query, keyed by match ID. Fresh for five minutes, kept for thirty | Reopening a match is instant |
| Revalidation | An `ETag` over the response body with `Cache-Control: private, no-cache` | A stored match rarely changes (a late timeline, a new rank snapshot, an erased player), so most revalidations are a `304` |
| Server work | Four bounded reads: the match, its participants, its timeline rows, the rank snapshots for its players | No N+1, no Riot call |
| Pagination | Unchanged | The detail does not touch it |
| Virtualization | Not in the first release. LGA-31 measures the list with several panels open at the largest page size first; CSS `content-visibility` is the cheap first step if it is needed | A virtualized list complicates focus, find-in-page and wrapped row heights |
| One or many open | Several matches can be open at once | Comparing two games is the common reason to open a second one; closing the first would shift the page under the pointer |
| What resets the open state | Changing the page, the page size, the queue filter, the search or the viewed player. A background refresh of the same page keeps it | The rows are different rows after those changes |
| URL state | None in the first release | Keeps pagination and filters the only URL state |

Found while preparing this document, and passed on to LGA-30: the list
endpoint loads the full participant rows, both JSON blobs included, for all ten
players of every match on the page. At the largest page size that is 10,000 rows
with blobs. The detail endpoint makes it safe to trim the list's loading to the
columns it uses.

## Wireframes

Proportions are indicative; the names and numbers are invented.

### Desktop, 1920 px: collapsed row and open panel

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ Ranked Solo   VICTORY   KDA 9.00   [runes][Champ][spells]   vs [Champ]   [5 v 5]   T I D B H V   ⌄       │
│ 16.15 · 2d    31:42     231 CS …   17   9/2/9                 K/D/A      icons     objectives            │
├──────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ [ Scoreboard ]   Matchup   Builds   Objectives                                                           │
│                                                                                                          │
│ VICTORY · Blue side       31 / 18 / 54       62.4k gold       T 9  I 2  D 3  B 1  H 1  V 6               │
│   Player                    Rank  K / D / A    KP   Damage         Taken  Gold   CS       Vis  Items     │
│   ────────────────────────  ────  ───────────  ───  ─────────────  ─────  ─────  ───────  ───  ────────  │
│   [C]18 ss rr Name#TAG      E2    4/2/9  6.5   42%  █████░░ 21.4k  28.1k  12.3k  214 7.1  22   ▣▣▣▣▣▣ ◉  │
│ ▌ [C]17 ss rr Viewed#EUW    E1    9/2/9  9.0   58%  ███████ 30.2k  19.4k  14.8k  231 7.3  31   ▣▣▣▣▣▣ ◉  │
│   … three more players                                                                                   │
│                                                                                                          │
│ DEFEAT · Red side         18 / 31 / 29       51.0k gold       T 3  I 0  D 1  B 0  H 0  V 0               │
│   (the same table)                                                                                       │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

`▌` marks the viewed player. `ss` are the summoner spells, `rr` the keystone and
the secondary tree.

### Laptop, 1366 px

The same panel. The Rank and Taken columns fold into the player and damage
cells (rank under the name, damage taken as a second line under the damage
bar), so the table fits without horizontal scrolling. From 1024 px down the
panel uses the phone layout.

### Phone, 390 px

```text
┌────────────────────────────────────┐
│ (today's stacked match card)       │
│ …                                  │
│ ┌────────────────────────────────┐ │
│ │           Details  ⌄           │ │
│ └────────────────────────────────┘ │
├────────────────────────────────────┤
│ [Scoreboard] Matchup Builds Object.│  four tabs share the width
│                                    │
│ VICTORY · Blue        31 / 18 / 54 │
│ 62.4k gold  T 9 I 2 D 3 B 1 H 1 V 6│
│ ┌────────────────────────────────┐ │
│ │ [C]18  Name#TAG        E2  TOP │ │
│ │ 4/2/9 · 6.5 KDA · 42% KP       │ │
│ │ █████░░ 21.4k dmg · 12.3k gold │ │
│ │ 214 CS (7.1) · 22 vision       │ │
│ │ ss rr   ▣ ▣ ▣ ▣ ▣ ▣  ◉         │ │
│ └────────────────────────────────┘ │
│ … four more players, then Red      │
└────────────────────────────────────┘
```

Each player is a card instead of a table row, so nothing scrolls sideways at
390, 360 or 320 px.

### Matchup, Builds and Objectives

```text
Matchup                              Builds                          Objectives
        You        vs   Opponent     [C] Name#TAG                    03:12  Blue  Voidgrub
KDA     9.0  ████░░  ░░░█  2.1       Keystone  Conqueror             06:40  Blue  Voidgrub ×2
Damage  30.2k ██████ ░░██  14.9k     Primary   Triumph · Alacrity …  09:58  Red   Dragon (Infernal)
Gold    14.8k █████░ ░░██  11.2k     Secondary Bone Plating · …      14:05  Blue  Turret · top
CS @10  82    █████░ ░███  71        Shards    AS · Adaptive · HP    20:31  Blue  Baron
Plates  3     ███░░░ ░░░█  1         Items     ▣ Name  ▣ Name …      31:42  end
```

## Accessibility and keyboard

- The expand control is a real `<button>` with `aria-expanded`, `aria-controls`
  and a name that identifies the match ("Show details: Ahri, victory, 2 days
  ago"). Enter and Space work natively.
- The panel is a `region` labelled by that button and follows it in the DOM, so
  Tab moves from the button straight into the panel. Focus stays on the button
  when the panel opens or closes.
- Escape closes the panel and returns focus to its button when focus is inside
  the panel and no tooltip or popover is open.
- Tabs use the existing Radix `Tabs`: arrow keys move between tabs, Home and End
  jump to the first and last, Tab leaves the tab list into the content.
- The scoreboard is a real table: a caption per team, column headers with
  `scope="col"`, the player cell as the row header. The phone cards are a list
  with labelled values.
- No information is carried by color alone. The result is a word, the side is
  named, the viewed player has a text marker for screen readers next to the
  visual one, and damage bars repeat their value as a number.
- Every icon has the name as its accessible text. Tooltips open on focus as well
  as on hover. The Builds tab shows names as visible text, so touch users need
  no tooltip.
- Loading shows a skeleton and sets `aria-busy`; the finished state and errors
  are announced politely. The error state has a Retry button.
- The panel opens without a height animation. Any fade respects
  `prefers-reduced-motion`.
- On a phone the Details button and the tabs are at least 44 px tall.
- The design system rules in [`frontend/AGENTS.md`](../frontend/AGENTS.md) apply
  unchanged: dark theme tokens, existing primitives, visible focus rings.

## Later phases and rejected ideas

Each is a separate decision with its own ticket; none is part of LGA-30 or
LGA-31.

| Idea | Tier | Cost | Assessment |
| --- | --- | --- | --- |
| Gold and XP graph, lead at 10 and 15 minutes | B | New per-minute storage (about 10 × 30 to 45 frames per match), ingestion change, one Riot call per stored match to backfill | The strongest next step: it answers "when was the game decided" |
| Build order and skill order | B | New event storage, same backfill | Useful for self-review, second priority |
| Bans and first-objective badges | B | Small new storage, same backfill | Cheap to store, modest value |
| Kill map and death review | B | New event storage with positions, a map rendering | Largest interface cost |
| Persist tier B now, show it later | B | Storage design without a consumer | Rejected: storage shaped without its interface tends to be wrong, and the backfill stays possible while Riot serves the matches |
| Ranks fetched on demand | C | Up to nine Riot calls per opened match against a development key | Rejected for viewing; a background job could warm snapshots later |
| Performance score, MVP badge | A | A formula | Rejected: not defensible, and close to what Riot's policy forbids |
| LP change in the detail | A | None | Left out to match the row; trivial to add if wanted |
| Deep link to an opened match | A | URL state next to pagination | Later, if sharing becomes a use case |
| "Expand all" with a batch endpoint | A | A second endpoint | No use case yet |

## Owner decisions

The owner reviewed the data hierarchy, the wireframes and the performance
trade-offs on 2026-12-23 and accepted every recommendation. A later change to
one of these is a new owner decision, recorded here.

| ID | Question | Decision | Not chosen |
| --- | --- | --- | --- |
| D1 | Scope of the first release | Tier A only, the four tabs above | Scoreboard only; adding a tier B part now, with its migration, ingestion change and backfill |
| D2 | How a match opens | Chevron button plus a click on the row background; several open at once; reset on page, filter, search or player change | Button only; one open at a time |
| D3 | Team order in the scoreboard | The viewed player's team first | Always blue first |
| D4 | Rank context | Stored snapshots only; an empty cell when none is stored | No rank at all; a background job that warms snapshots (still open as a later ticket) |
| D5 | ARAM | Scoreboard, Builds and a turrets-and-inhibitors Objectives tab; no Matchup | Scoreboard only for ARAM |
| D6 | Performance score or MVP badge | None | A simple, clearly labelled heuristic |
| D7 | Phone layout | Player cards, no sideways scrolling | A horizontally scrolling table |

**Pending owner confirmation (D4a).** D4 was approved as "stored snapshots
only". The review of this document then found that only Solo/Duo snapshots are
stored, which D4 did not consider. The contract's default is the player's
Solo/Duo rank in every queue, labelled as such; the alternative is no badge
outside Solo/Duo games. The review also found that a snapshot is written only
when the rank changes: with the ±14 day window, a rank that stayed the same for
longer shows no badge. The alternative there is the latest snapshot before the
match, however old, which is exact for tracked players (their rank is re-read
on every sync) and can be outdated for everyone else. The owner has not chosen
on either point yet, and the approval above does not cover them. Showing a Flex
rank would need Flex snapshots first, which is a later decision.

## Guidance for the follow-on tickets

**LGA-30 (API and data model)**

- Implement `GET /api/v1/matches/{match_id}/detail` with the contract above as
  Pydantic response models; no Alembic revision is needed for the first release.
- Build the response from typed projections. Never pass `runes` or
  `advanced_stats` through.
- Verify each `laning` field against stored matches before exposing it.
- Test the `null` rule for the five `challenges` values with a row built by the
  real ingestion from an empty `challenges` object, not with hand-set NULL
  columns.
- Measure the payload and the endpoint's time on real rows and record both.
- Trim the list endpoint's participant loading to the columns it uses.
- Add the `ETag` handling and cover `404`, partial participants, a missing
  timeline, a remake and an ARAM match in tests.

**LGA-31 (expandable entries)**

- Add the expand control without breaking the 1920×1080 one-line row.
- Add item, rune and stat-shard static data to the Data Dragon helper.
- Build the panel from the existing primitives (`Tabs`, `Tooltip`, table,
  skeleton); no new dependency is expected.
- Measure the list with several panels open at page size 1000 before deciding
  on virtualization.
- Cover 1920×1080 and 390 px, the documented Match History viewports, plus
  1366, 1024, 360 and 320 px, and the keyboard path, in Playwright.
