# Playstyle Card Model

> **Status:** Owner-approved LGA-33 contract (2026-12-23). Nothing in this
> document is implemented yet. The owner's decisions are recorded under
> [Approval record](#approval-record).
>
> **Authority:** The audit of the legacy Playstyle Analysis model, the evidence
> collected for its replacement, and the version 2 model and card contract for
> Player Overview. It does not change runtime behavior by itself: LGA-34
> implements it, and code and tests become the mechanical authority when that
> ticket lands.

## Goal and boundaries

The Playstyle card answers one question on Player Overview: **how does this
player's ranked play differ from other players of the same role and rank?** It
replaces the parked Playstyle Analysis model, whose thresholds were never
checked against data.

- The card lives on Player Overview. No Playstyle Analysis or Player Analysis
  page is introduced.
- The model reads only what the application already stores for a match
  participant. It adds no Riot request and no ingestion job.
- Every number in [Evidence](#evidence) was measured on the sample described
  there. Where the sample cannot support a rule, the model has no such rule.
- Raw match data collected for the research is not in the repository; only
  aggregates are.

## Legacy model audit

The legacy model is the `backend/app/features/playstyle_analysis/` package. It
has no job and no frontend caller: the dedicated page and its component were
removed in August 2026, and the package was kept for this decision.

### What it does, end to end

| Aspect | Legacy behavior | Assessment |
| --- | --- | --- |
| **Games read** | The player's 100 newest stored participant rows. | No queue filter, so ranked, normal and ARAM games are averaged together; remakes are included; the window is a row count, not a time span. |
| **Minimum sample** | None in the model: one stored game yields a full set of tags. The removed interface disabled its button below 10 analyzed matches. | A tag from three games looked exactly like a tag from a hundred. |
| **Normalization** | Per-game averages of raw totals for most tags; a team share for three; a per-minute rate for two. | No role, champion, rank or game-length context. [Finding 1](#finding-1-raw-numbers-describe-the-role-not-the-player) shows what that costs. |
| **Tags** | 56 fixed rules in `config.py`, each one threshold on one aggregate. | See the [tag inventory](#legacy-tag-inventory-and-verdicts). |
| **Where the thresholds came from** | All 56 arrived in three commits between 29 January and 1 February 2026 (20, then 26, then 56 tags) and no value has changed since. | No commit, test or document cites a distribution or a source for any of them. |
| **Summary figures** | Games, wins, losses, win rate, win rate of the newest 10 games, average kills, deaths, assists and KDA, main role with its win rate, most played champion with its win rate. | Main role appears only above 50% of games; the champion is narrowed to that role. Win rate and KDA repeat the Player Card. |
| **Storage** | `core.playstyle_analyses`: one row per player, overwritten on every run; tags and summary as JSON. | No model version and no history. A stored result cannot say which rules produced it. |
| **API** | `POST /api/v1/playstyle-analysis/analyze` and `GET /api/v1/playstyle-analysis/player/{puuid}`. | `force_reanalyze` is accepted and never read: every request recomputes. |
| **Side effects** | Sets `players.last_playstyle_analysis` and marks the player's newest 100 matches `fully_analyzed`. | The flag is chosen by match ID order rather than start time, and other features read it to skip a Riot fetch. An analysis card should not write ingestion state. |
| **Freshness** | The row's `updated_at`, shown as "Updated … ago". | Says when the rules last ran, not how fresh the matches under them were. |
| **Tooltips** | Each tag stores a sentence built from its template and its value, such as "Averages 6.2 CS per minute." | Worth keeping. Two templates state the wrong thing (below). |
| **Interface** | A 20px title, a marketing sentence, four summary tiles, then every met tag in an unbounded wrapping row. | Card height grew with the tag count; the audit below measures that count. |

### Rules that are wrong as written

These defects are independent of any threshold value:

- **Complementary pairs.** `aggresive_laner` (first-blood kill in at least 20%
  of games) and `passive_laner` (under 20%) cover every player between them, as
  do `visionary` (vision score of at least 20) and `blind` (at most 20). One of
  each pair is always shown, so neither carries information.
- **`thief` cannot fire.** It requires an *average* of one stolen objective per
  game, while `epic_thief` requires a *total* of one. The `percentage_matches`
  value on both is never read.
- **Surrender tags blame the player for the other team.** `never_surrender` and
  `ff15` count matches that ended in any surrender, including the opponents',
  and describe the result as "Surrenders X% of games".
- **`pentakiller` reports a total as an average** ("Averages 2 pentakills per
  game").
- **`healer` is not healing allies.** It reads Riot's `totalHeal`, which is
  dominated by a champion's own sustain.
- **`splitpusher` counts turret last hits**, not time spent in a side lane.
- **`nolifer` is account age** (summoner level 500), unrelated to how the
  player plays.
- **Side preference is declared from any 5-point win-rate gap** between blue
  and red side, with no regard for how many games stand behind each rate.

<!-- GENERATED:BEGIN -->

### Legacy tag inventory and verdicts

The legacy tag engine itself, unchanged, was run on 240 sampled players, each on
their 25 newest Ranked Solo/Duo games. That is the engine at its best: in the
application it also mixes queues.

- **It is dense.** A player gets 19.9 tags on average, and between 13 and 26.
- **It is unstable.** Split a player's games into odd and even ones and run the
  engine on each half: 8.9 tags differ between the two halves of the same
  player.
- **Some tags are nearly everyone's:** Passive Laner, Corpse, Champion DPS,
  Objective DPS, Plate Eater, {role} Main (each on at least 80% of players).
- **Some never fire:** Thief, Roamin'n'Slammin, Escape Artist, Takes All Kills,
  Duelist.
- **38 tags are removed and 18 are replaced** by a signal of the new model. No
  threshold is carried over.

*Players tagged* is the share of sampled players with the tag. *Lowest to
highest role* is that share by the player's main role. *Repeats (κ)* is Cohen's
kappa between the odd and even halves: 1 means the same players get the tag in
both halves, 0 means no better than chance.

| Tag | Rule as written | Players tagged | Lowest to highest role | Repeats (κ) | Verdict |
| --- | --- | --- | --- | --- | --- |
| Aggressive Laner | First-blood kill in ≥ 20% of games | 9% | 0% to 25% | 0.19 | **Replaced.** Early Fights; first-blood rate does not repeat |
| Passive Laner | First-blood kill in < 20% of games | 91% | 75% to 100% | 0.19 | **Replaced.** Early Fights; complement of the tag above |
| Splitpusher | ≥ 2 turret kills per game | 7% | 0% to 22% | 0.51 | **Removed.** Turret last hits follow wins; covered by Objective Share |
| Slayer | ≥ 5 kills per game | 77% | 22% to 96% | 0.57 | **Removed.** Fits most non-supports; merged into Damage Share |
| Corpse | ≥ 5 deaths per game | 88% | 78% to 92% | 0.35 | **Replaced.** Death Share; the raw count fits almost everyone |
| KDA Player | KDA ≥ 2.5 | 30% | 10% to 42% | 0.47 | **Removed.** Follows the result of the game |
| Colorblind | Dead ≥ 10% of game time | 80% | 68% to 92% | 0.51 | **Removed.** Fits most players; same signal as Death Share |
| Potion Lover | ≥ 2 potions per game | 22% | 2% to 40% | 0.55 | **Removed.** A stable habit, but it answers no question about play |
| Warden | ≥ 8 wards placed per game | 74% | 62% to 100% | 0.65 | **Replaced.** Ward Placing, per minute and per role |
| Pentakiller | Any pentakill in the window | 4% | 0% to 9% | −0.02 | **Removed.** A rare event, not a tendency |
| Healer | ≥ 7,000 total healing per game | 52% | 34% to 98% | 0.59 | **Removed.** Champion kit; mislabelled self-sustain |
| Visionary | Vision score ≥ 20 per game | 72% | 51% to 100% | 0.60 | **Replaced.** Ward Placing; raw score follows role and game length |
| Champion DPS | ≥ 15,000 damage to champions per game | 91% | 60% to 100% | 0.62 | **Removed.** Fits almost every non-support; merged into Damage Share |
| Farmer | ≥ 150 CS per game | 66% | 0% to 89% | 0.71 | **Replaced.** Farming; the raw count only says not-a-support |
| Good At Farming | ≥ 6.5 CS per minute | 35% | 0% to 51% | 0.67 | **Replaced.** Farming (high end) |
| Bad At Farming | ≤ 5 CS per minute | 29% | 7% to 98% | 0.83 | **Replaced.** Farming (low end); the fixed bar labels supports |
| Assisting | ≥ 8 assists per game | 49% | 12% to 96% | 0.50 | **Removed.** Role proxy; assists follow the result |
| Fogmaker | ≥ 3 wards killed per game | 30% | 2% to 84% | 0.72 | **Replaced.** Ward Clearing, per minute and per role |
| Thief | Average of ≥ 1 stolen objective per game | 0% | 0% to 0% | – | **Removed.** Cannot fire as written |
| Team Solo Kill | ≥ 1.5 solo kills per game | 50% | 12% to 80% | 0.47 | **Removed.** Real signal, but the same one as Damage Share |
| Resourceful | ≥ 400 gold per minute | 65% | 10% to 85% | 0.69 | **Removed.** Follows the result and the role; merged into Damage Share |
| Roamin'n'Slammin | ≥ 2 roam kills per game | 0% | 0% to 0% | – | **Removed.** Never fires; roam kills barely repeat |
| Camps Thief | ≥ 7 enemy jungle camps per game | 11% | 0% to 56% | 0.68 | **Removed.** Junglers only; weak signal |
| Objective DPS | ≥ 7,000 objective damage per game | 81% | 24% to 100% | 0.62 | **Replaced.** Objective Share |
| Plate Eater | ≥ 2 turret plates per game | 100% | 100% to 100% | – | **Removed.** Fits every player; follows the result |
| Lifesaver | ≥ 1 ally saved per game | 10% | 0% to 42% | 0.44 | **Removed.** Champion kit |
| Escape Artist | ≥ 1 single-digit-HP survival per game | 0% | 0% to 0% | – | **Removed.** Never fires; does not repeat |
| Sniper | ≥ 30 skillshots hit per game | 37% | 8% to 56% | 0.63 | **Removed.** Champion kit |
| Ninja | ≥ 35 skillshots dodged per game | 44% | 33% to 55% | 0.05 | **Removed.** Does not repeat |
| Team Player | Kill participation ≥ 50% | 15% | 0% to 40% | 0.19 | **Replaced.** Kill Participation (high end) |
| Golden Leader | ≥ 1,000 gold ahead of the lane opponent | 16% | 10% to 23% | 0.26 | **Removed.** Follows the result of the game |
| Front Line | ≥ 25% of team damage taken | 9% | 0% to 32% | 0.50 | **Replaced.** Damage Taken Share (high end) |
| Stunning | ≥ 18 immobilizations per game | 52% | 21% to 82% | 0.52 | **Removed.** Champion kit |
| Going In | ≥ 1 kill near an enemy turret per game | 71% | 30% to 90% | 0.39 | **Removed.** Same signal as Damage Share; follows the result |
| Give Me Those | ≥ 1 stolen buff per game | 5% | 0% to 29% | 0.62 | **Removed.** Junglers only; does not repeat |
| Heavy Hitter | ≥ 28% of team damage | 3% | 0% to 5% | 0.41 | **Replaced.** Damage Share (high end) |
| A Money Well Spent | ≥ 2 control wards bought per game | 26% | 2% to 82% | 0.81 | **Replaced.** Control Wards, per minute and per role |
| Epic Thief | Any epic monster steal in the window | 36% | 18% to 80% | 0.28 | **Removed.** Does not repeat |
| Warrior | More physical than magic damage in ≥ 60% of games | 37% | 6% to 70% | 0.71 | **Removed.** Champion kit |
| Wizard | More magic than physical damage in ≥ 60% of games | 44% | 6% to 84% | 0.70 | **Removed.** Champion kit |
| Prefers Blue Side | Blue-side win rate ≥ 5 points higher | 37% | 31% to 48% | −0.01 | **Removed.** Noise |
| Prefers Red Side | Red-side win rate ≥ 5 points higher | 44% | 30% to 57% | −0.07 | **Removed.** Noise |
| No-Lifer | Summoner level ≥ 500 | 25% | 12% to 30% | 1.00 | **Removed.** Account age, not play |
| {champion} OTP | One champion in ≥ 80% of games | 7% | 5% to 11% | 0.48 | **Removed.** MAIN CHAMPION shows the share |
| {champion} Main | One champion in ≥ 50% of games | 21% | 11% to 30% | 0.36 | **Removed.** Duplicates MAIN CHAMPION |
| {role} Main | One role in ≥ 50% of games | 80% | 75% to 84% | 0.45 | **Removed.** Duplicates MAIN ROLE |
| Never Surrender | ≤ 10% of games end in a surrender | 9% | 2% to 15% | −0.03 | **Removed.** Counts either team's surrender; does not repeat |
| FF15 | ≥ 30% of games end in a surrender | 14% | 10% to 19% | 0.07 | **Removed.** Counts either team's surrender; does not repeat |
| Resourceless | ≤ 350 gold per minute | 17% | 0% to 70% | 0.76 | **Removed.** Labels supports |
| Golden Deficiter | ≥ 1,000 gold behind the lane opponent | 21% | 13% to 26% | 0.21 | **Removed.** Follows the result of the game |
| Solo Player | Kill participation ≤ 30% | 1% | 0% to 8% | 0.29 | **Replaced.** Kill Participation (low end) |
| Takes All Kills | Kills-to-assists ratio ≥ 4 in ≥ 40% of games | 0% | 0% to 0% | – | **Removed.** Never fires |
| Blind | Vision score ≤ 20 per game | 28% | 0% to 49% | 0.62 | **Replaced.** Ward Placing (low end); complement of Visionary |
| Back Line | ≤ 18% of team damage taken | 35% | 4% to 64% | 0.51 | **Replaced.** Damage Taken Share (low end) |
| Duelist | Solo-kills-to-assists ratio ≥ 4 in ≥ 30% of games | 0% | 0% to 0% | 0.00 | **Removed.** Never fires |
| Ignores Objectives | < 10% of team objective damage in ≥ 40% of games | 28% | 2% to 92% | 0.71 | **Replaced.** Objective Share (low end); the fixed bar labels supports |

### The four tags LGA-33 names

- **Potion Lover** (22% of players) is a real habit: potion buying repeats from
  game to game better than most combat numbers (player share 0.32). It is also
  unrelated to winning (r = 0.00) and to every retained signal (strongest link r
  = +0.14). It tells the reader nothing about how the player plays, so it is
  **removed**. Of the novelty tags it is the only one the data would let the
  owner keep.
- **Prefers Red Side / Prefers Blue Side** go to 81% of players between them,
  and κ is −0.07 and −0.01: the preference found in one half of a player's games
  is as likely as not to be reversed in the other half. **Removed** as noise.
- **Team Solo Kill** (50%) ranges from 12% to 80% by role, so it mostly names
  the role. Solo kills do repeat (player share 0.14), but between players they
  move with Damage Share (r = +0.71) and Early Fights (r = +0.64). **Removed**:
  a player who solo kills is already described by those two.
- **A Money Well Spent** (26%) goes to 82% of supports and 2% of top laners: a
  fixed count of two control wards is a role test. The habit under it is the
  most repeatable signal measured (player share 0.44 to 0.65 depending on the
  role). **Replaced** by Control Wards, compared within role and rank.

## Evidence

### Sample

| | |
| --- | --- |
| **Source** | Riot Games API on 23 December 2026: LEAGUE-V4 on the EUN1 platform for the players, MATCH-V5 for their games. |
| **Players** | 240 players drawn from random pages of the Ranked Solo/Duo ladder, with a fixed quota per tier: Iron–Bronze 44, Silver–Gold 64, Platinum–Emerald 64, Diamond+ 68. A player qualifies with at least 40 ranked games this split and at least 15 in the last 60 days. |
| **Games** | Each player's 25 newest Ranked Solo/Duo games of the last 60 days. For 40 of them, up to 100 games of the last 180 days. |
| **After exclusions** | 8,380 matches and 83,800 participant-games, played 7 July 2026 to 23 December 2026 on patches 16.13 to 16.24; 94% of the matches are from the newest five patches. Excluded: 274 remakes, 81 games under 10 minutes, 15 without all five positions. |
| **Reference group** | The other nine players of every game: 75,280 participant-games. They give the mean and standard deviation of every signal per role and rank band; a game's band is the sampled player's. |
| **Ranked population** | Iron–Bronze 20%, Silver–Gold 43%, Platinum–Emerald 32%, Diamond+ 5% of the 1,729,091 ranked Solo/Duo entries on EUNE that day. |

### Method

1. **A signal is one number per game.** Counts are divided by game minutes or by
   the team's total, so a long game or a bloodbath does not look like a habit.
2. **Standardize within role and rank band.** Each game becomes a z-score
   against the reference group of the same role and band, clipped to ±3 so one
   freak game cannot carry an average.
3. **Role and rank effect:** the share of a raw signal's variance explained by
   role, and by band within role (bias-corrected, ε²).
4. **Champion effect:** the share of the differences between players that
   disappears when each game is compared with the average of its own champion in
   that role instead.
5. **Result effect:** the correlation between a game's z-score and winning that
   game.
6. **Repeatability:** the intraclass correlation ICC(1) of the z-scores, the
   share of the variance that belongs to the player rather than to the single
   game, with a 90% interval from a bootstrap over players. The Spearman–Brown
   formula turns it into the reliability of an *n*-game average.
7. **Redundancy:** the correlation between players' averages of two signals.
8. **Legacy check:** the real legacy engine on the same games, whole and in
   halves.
9. **Best role and champion:** a permutation test of whether a player's win rate
   differs between their champions at all, a hold-out test (choose on older
   games, score on newer ones) and a simulation of every candidate rule.
10. **Retest:** the 100-game histories, scored on the newest 50 games and again
    on the 50 before them.

### Finding 1: Raw numbers describe the role, not the player

Before any player is considered, the role alone explains most of several raw
numbers. A fixed threshold on them is a role test:

| Raw number | Variance explained by role |
| --- | --- |
| CS per minute | 72% |
| Vision score per minute | 68% |
| Wards placed per minute | 66% |
| Share of team objective damage | 51% |
| Control wards bought per minute | 43% |
| Share of team turret damage | 42% |
| Share of team gold | 40% |
| Share of team damage taken | 33% |
| Share of team damage to champions | 26% |
| Share of team deaths | 1% |

The legacy tags show the consequence: Bad At Farming goes to 98% of supports,
Ignores Objectives goes to 92% of supports, Fogmaker to 84%, Resourceless to
70%, Assisting to 96%. Death Share is the exception: every role dies alike.

### Finding 2: Rank moves farming and vision, so the comparison needs a rank band

Average of each signal by rank band, in standard deviations of the role (0 is
the role's average over all bands):

| Signal | Iron–Bronze | Silver–Gold | Platinum–Emerald | Diamond+ |
| --- | --- | --- | --- | --- |
| Ward Clearing | −0.55 | −0.19 | +0.10 | +0.38 |
| Farming | −0.47 | −0.18 | +0.07 | +0.35 |
| Control Wards | −0.32 | −0.10 | +0.10 | +0.18 |
| Kill Participation | −0.18 | −0.07 | 0.00 | +0.16 |
| Ward Placing | −0.25 | +0.03 | +0.07 | +0.07 |
| Early Fights | −0.11 | −0.03 | +0.03 | +0.06 |
| Damage Taken Share | 0.00 | 0.00 | −0.01 | +0.01 |
| Death Share | 0.00 | +0.01 | 0.00 | 0.00 |
| Damage Share | +0.02 | +0.02 | −0.01 | −0.02 |
| Objective Share | +0.05 | +0.02 | −0.01 | −0.03 |

- **Three signals climb with rank.** From the lowest band to the highest, Ward
  Clearing rises by 0.93, Farming rises by 0.82 and Control Wards by 0.50
  standard deviations. Without a rank band, every Diamond player would be a
  "Strong Farmer" and every Bronze player a weak one, which says nothing about
  either.
- **The team shares do not move with rank,** because a share is measured against
  teammates of the same rank.
- **Four bands are enough.** Inside a band, the tier explains at most 0.5% of
  any retained signal.
- **The cost of an unknown rank.** Scoring every sampled player against
  Silver–Gold instead of their own band keeps 79% to 87% of the tags of
  Iron–Bronze and Platinum–Emerald players, but gives Diamond+ players 184 tags
  where they earn 108. The fallback is acceptable only for a player without a
  stored rank.
- **The reference values held over the patches with enough games.** On each
  patch from 16.20 to 16.24 (at least 2,000 reference games each), the reference
  group's average z-score stays within ±0.06 for every retained signal.

### Finding 3: Some numbers are the champion, not the player

For some signals, most of what separates one player from another disappears once
each game is compared with other games on the same champion. A tag on them names
the champion pool:

| Signal | Differences between players that are champion choice |
| --- | --- |
| Allies saved | 95% |
| Immobilizations per minute | 87% |
| Magic share of damage dealt | 84% |
| Healing and shielding of allies | 82% |
| Skillshots hit per minute | 80% |
| Total healing per minute | 74% |
| Damage mitigated per minute | 65% |
| *Share of team damage taken (retained)* | 49% |
| *Share of team damage to champions (retained)* | 29% |
| *CS per minute (retained)* | 23% |
| *Control wards bought per minute (retained)* | 5% |

This removes the legacy Sniper, Stunning, Healer, Lifesaver, Warrior and Wizard.

**Damage Taken Share sits on the line.** 49% of its differences between players
are champion choice (90% interval 40% to 58%), where no other retained signal
exceeds 29%. A sample of this size cannot say on which side of one half it
falls. Its tags are also the least lasting in the retest of Finding 8: 4 of 12
are shown again in the other 50 games, against 34 of 68 over all signals. It is
retained because it is the only signal for where a player stands in a fight, and
Front Line and Back Line should be read as "picks and plays to stand in front"
rather than as pure behaviour. The owner decided to keep it ([approval
record](#approval-record)).

### Finding 4: Some numbers are the result of the game

A signal that moves with winning describes the last few results, which the
Player Card already shows. Signals whose game value correlates with winning that
game at |r| ≥ 0.30 are not used:

| Signal | Correlation with winning the game |
| --- | --- |
| Gold lead over the lane opponent | +0.54 |
| Turret plates | +0.53 |
| KDA | +0.50 |
| Turret damage per minute | +0.46 |
| Deaths per minute | −0.45 |
| Turret kills | +0.43 |
| Gold per minute | +0.43 |
| Pick kills with an ally | +0.40 |
| Assists per minute | +0.39 |
| Share of the game spent dead | −0.37 |
| Bounty gold | −0.35 |
| Largest level lead over the lane opponent | +0.35 |
| Kills near an enemy turret | +0.34 |
| Kills per minute | +0.31 |

The ten retained signals lie between −0.01 and +0.24. This is also why the tags
carry no good-or-bad colour: apart from the signals that climb with rank, more
of something is not better play, only different play.

### Finding 5: Most numbers need many games, and some never repeat

*Player share* is the part of a signal's game-to-game variance that belongs to
the player (ICC, all roles pooled, 90% interval). *Games for 0.70* is how many
games an average needs before 70% of it is the player and 30% is luck.

| Signal | Player share | Games for 0.70 | Verdict |
| --- | --- | --- | --- |
| Control wards bought per minute | 0.47 (0.41 to 0.52) | 3 | **Retained** as Control Wards |
| Wards placed per minute | 0.41 (0.36 to 0.45) | 4 | **Retained** as Ward Placing |
| CS per minute | 0.27 (0.24 to 0.31) | 7 | **Retained** as Farming |
| Share of team damage taken | 0.19 (0.16 to 0.22) | 10 | **Retained** as Damage Taken Share |
| Share of team damage to champions | 0.17 (0.14 to 0.21) | 12 | **Retained** as Damage Share |
| Wards cleared per minute | 0.16 (0.13 to 0.19) | 13 | **Retained** as Ward Clearing |
| Share of team deaths | 0.16 (0.13 to 0.19) | 13 | **Retained** as Death Share |
| Share of team objective damage | 0.11 (0.08 to 0.13) | 20 | **Retained** as Objective Share |
| Early takedowns | 0.08 (0.06 to 0.10) | 27 | **Retained** as Early Fights |
| Kill participation | 0.08 (0.06 to 0.09) | 29 | **Retained** as Kill Participation |
| Early laning gold and XP lead | 0.03 (0.01 to 0.04) | 84 | Removed: does not repeat |
| First-tower takedown | 0.02 (0.01 to 0.03) | 122 | Removed: does not repeat |
| First-blood kill | 0.01 (0.00 to 0.02) | 179 | Removed: does not repeat |
| Skillshots dodged per minute | 0.01 (0.00 to 0.02) | 188 | Removed: does not repeat |
| Epic monster steals | 0.00 (0.00 to 0.01) | 650 | Removed: does not repeat |
| Survived on single-digit health | 0.00 (0.00 to 0.01) | – | Removed: does not repeat |

First blood is the clearest case. The legacy Aggressive Laner and Passive Laner
rest on it, and it would take about 179 games before a player's first-blood rate
says more about the player than about luck.

**The player share depends on the role.** Among players on their main role (at
least 8 games), the same signal can be a strong habit in one role and noise in
another:

| Signal | Top | Jungle | Middle | Bottom | Support |
| --- | --- | --- | --- | --- | --- |
| Control Wards | 0.44 | 0.65 | 0.53 | 0.46 | 0.49 |
| Ward Placing | 0.49 | 0.57 | 0.45 | 0.50 | 0.50 |
| Ward Clearing | 0.13 | 0.23 | 0.12 | 0.16 | 0.34 |
| Farming | 0.31 | 0.27 | 0.26 | 0.33 | – |
| Damage Share | 0.17 | 0.09 | 0.14 | 0.18 | 0.41 |
| Damage Taken Share | 0.27 | 0.31 | 0.28 | 0.23 | 0.24 |
| Death Share | 0.20 | 0.18 | 0.17 | 0.13 | 0.19 |
| Objective Share | 0.10 | 0.14 | 0.18 | 0.10 | 0.20 |
| Early Fights | 0.16 | 0.06 | 0.13 | 0.06 | 0.08 |
| Kill Participation | 0.10 | 0.05 | 0.10 | 0.07 | 0.09 |

Ward clearing is a habit in the Support role (0.34) and close to noise in Middle
(0.12); early fighting separates Top players (0.16) and hardly Jungle players
(0.06); damage share ranges from 0.09 (Jungle) to 0.41 (Support). One pooled
constant would hand most tags to the roles where players differ most. The model
therefore scores a player on their main role with that role's constants. Each
cell rests on 38 to 50 players; the intervals are in the [reference
values](playstyle-model-reference.json).

### Finding 6: Many numbers say the same thing

Between players, signals that correlate at |r| ≥ 0.70 are one tendency under
several names. One is kept per group, the most repeatable:

| Kept | Says the same (correlation between players) |
| --- | --- |
| Damage Share | Damage to champions per minute +0.95; Kills per minute +0.80; Share of team gold +0.79; Gold per minute +0.78; Share of team kills +0.79; Solo kills per minute +0.71; Gold lead over the lane opponent +0.72 |
| Death Share | Deaths per minute +0.91; Share of the game spent dead +0.87 |
| Objective Share | Share of team turret damage +0.85 |
| Ward Placing | Vision score per minute +0.81 |
| Farming | Share of team gold +0.73 |

The ten retained signals are distinct: their strongest link is Early Fights with
Kill Participation at +0.65. The three vision signals are three habits, not one:
Ward Placing with Control Wards +0.35, with Ward Clearing +0.09.

**Every candidate that was not retained,** with the number that decided it:

| Signal | Deciding number | Reason |
| --- | --- | --- |
| Bounty gold | 219 games for 0.70 | Does not repeat |
| Early laning gold and XP lead | 84 games for 0.70 | Does not repeat |
| Epic monster steals | 650 games for 0.70 | Does not repeat |
| First-blood kill | 179 games for 0.70 | Does not repeat |
| First-tower takedown | 122 games for 0.70 | Does not repeat |
| Kills under own turret | 89 games for 0.70 | Does not repeat |
| Skillshots dodged per minute | 188 games for 0.70 | Does not repeat |
| Survived on single-digit health | more than 999 games for 0.70 | Does not repeat |
| Allies saved | 95% champion | Champion kit |
| Damage mitigated per minute | 65% champion | Champion kit |
| Healing and shielding of allies | 82% champion | Champion kit |
| Immobilizations per minute | 87% champion | Champion kit |
| Magic share of damage dealt | 84% champion | Champion kit |
| Skillshots hit per minute | 80% champion | Champion kit |
| Total healing per minute | 74% champion | Champion kit |
| Assists per minute | r = +0.39 with winning | Follows the result |
| Deaths per minute | r = −0.45 with winning | Follows the result |
| Gold lead over the lane opponent | r = +0.54 with winning | Follows the result |
| Gold per minute | r = +0.43 with winning | Follows the result |
| KDA | r = +0.50 with winning | Follows the result |
| Kills near an enemy turret | r = +0.34 with winning | Follows the result |
| Kills per minute | r = +0.31 with winning | Follows the result |
| Largest level lead over the lane opponent | r = +0.35 with winning | Follows the result |
| Pick kills with an ally | r = +0.40 with winning | Follows the result |
| Share of the game spent dead | r = −0.37 with winning | Follows the result |
| Turret damage per minute | r = +0.46 with winning | Follows the result |
| Turret kills | r = +0.43 with winning | Follows the result |
| Turret plates | r = +0.53 with winning | Follows the result |
| Damage to champions per minute | r = +0.95 with Damage Share | Same signal |
| Share of team gold | r = +0.79 with Damage Share | Same signal |
| Share of team kills | r = +0.79 with Damage Share | Same signal |
| Share of team turret damage | r = +0.85 with Objective Share | Same signal |
| Vision score per minute | r = +0.81 with Ward Placing | Same signal |
| Presence at epic monsters | 35 games for 0.70 | A team outcome; barely repeats |
| Laning-phase gold and XP lead | 50 games for 0.70 | Barely repeats |
| Roam kills | 38 games for 0.70 | Barely repeats |
| Solo share of own kills | 44 games for 0.70 | Barely repeats |
| Enemy jungle camps taken | r = +0.47 with Farming | Junglers only; overlaps Farming |
| Solo kills per minute | r = +0.71 with Damage Share | Overlaps Damage Share and Early Fights |
| Multikills | r = +0.65 with Damage Share | Overlaps Damage Share; barely repeats |
| Outnumbered kills | r = +0.65 with Damage Share | Overlaps Damage Share; barely repeats |
| Potions bought | r = 0.00 with winning | Repeats, but answers no question about play |
| Jungle CS at 10 minutes | r = +0.61 with Farming | Same question as Farming |
| Lane CS at 10 minutes | r = +0.67 with Farming | Same question as Farming |
| Largest CS lead over the lane opponent | r = +0.59 with Farming | Same question as Farming, and depends on the opponent |
| Vision lead over the lane opponent | r = +0.62 with Ward Placing | Same question as Ward Placing, and depends on the opponent |

### Finding 7: Win rate cannot name a best role or champion

- **The naive rule picks noise.** The champion with the highest win rate in 25
  games was played 2 times at the median, 71% of the picks rest on one or two
  games, and 84% show a 100% win rate. For roles, 33% of the picks rest on one
  or two games.
- **There is little to find.** A player's true win rate differs between their
  champions by about 5.9 points (one standard deviation; permutation test p =
  0.047) and between their roles by about 3.9 points (p = 0.07). Differences
  this small sit at the edge of what 236 players can show at all, and the
  sampling error of a win rate over 10 games is 16 points.
- **No rule recovers it.** Simulated on the sampled champion pools, a rule that
  knew the truth would pick a champion 3.7 points above the player's own
  average. The best of 15 tested rules (raw win rate with a minimum, a Wilson
  lower bound, and shrinkage toward the player's average) gains 1.4 points, and
  its pick is in truth *below* the player's average 40% of the time. For roles
  the gain is under 0.5 points for every rule.
- **Hold-out agrees.** Choosing on the older half of each player's games and
  scoring on the newer half, the champion picked by the 5-game rule won 48.4% of
  622 later games, against 47.1% for all later games of the same players.
- **The one role effect the data shows** is the plain one: players won 51.3% of
  3,824 games on their main role and 47.7% of 1,652 games off it.
- **Held to the tags' own standard, the answer is a number of games.** A win
  rate over *n* games on a champion has a reliability of 0.70 as a measure of
  the player's true edge on that champion only from about 170 games on it; for a
  role, from about 390. No window of recent games holds that.

`BEST` would therefore claim something the data cannot support. What can be
shown honestly is the literal record: the role and champion with the highest win
rate among those played often enough, with wins and losses beside it. The
minimum does not make the pick more correct. It decides whether the field is
noise or a repeat of the main role and champion:

*40 long histories: the pick in the newest 50 games, compared with the pick in
the 50 games before them.*

| Minimum games | Players without a pick | Only one champion qualifies | Champion picked is also the most played | Same pick in the other 50 games | Games behind the pick (median) |
| --- | --- | --- | --- | --- | --- |
| 3 | 0% | 5% | 20% | 10% | 5 |
| 5 | 2% | 8% | 31% | 15% | 7 |
| 8 | 10% | 42% | 61% | 44% | 15 |
| 10 | 20% | 50% | 75% | 47% | 16 |
| 12 | 28% | 52% | 79% | 48% | 17 |
| 15 | 38% | 52% | 84% | 48% | 17 |

| Minimum games | Players without a pick | Only one role qualifies | Role picked is also the most played | Same pick in the other 50 games | Games behind the pick (median) |
| --- | --- | --- | --- | --- | --- |
| 3 | 0% | 18% | 45% | 52% | 20 |
| 5 | 0% | 22% | 48% | 48% | 23 |
| 8 | 0% | 38% | 70% | 55% | 30 |
| 10 | 0% | 45% | 75% | 65% | 32 |
| 12 | 0% | 52% | 80% | 65% | 32 |
| 15 | 5% | 65% | 82% | 68% | 34 |

For comparison, the most played champion is the same in both windows for 62% of
these players and the most played role for 72%. With a low minimum the field
names a different champion than MAIN CHAMPION and changes its mind in the next
window; with a high minimum it settles and mostly repeats MAIN CHAMPION.

### Finding 8: What the rule produces

The [rule](#which-tags-are-shown) applied to the 236 sampled players on their 25
newest games, where fewer signals are eligible than in the model's 50-game
window:

| Strength threshold | Tags per player (mean) | Median | 90th percentile | Most | Players with no tag | Players over six |
| --- | --- | --- | --- | --- | --- | --- |
| 0.75 | 2.7 | 3.0 | 5 | 6 | 6% | 0% |
| 1.0 (adopted) | 1.8 | 2.0 | 4 | 5 | 15% | 0% |
| 1.25 | 1.1 | 1.0 | 3 | 5 | 39% | 0% |

**Retest at the model's window.** The 40 long histories (at least 80 games; the
newest 50 span 28 days at the median) were scored twice: on the newest 50 games
and on the 50 before them.

| Strength threshold | Tags per player | Median | Most | No tag | Over six | Shown again in the other 50 games | Same side, under the threshold | Not eligible there | Other side of average | Strength still at least 0.5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0.75 | 3.2 | 3.0 | 7 | 5% | 2% | 53% | 30% | 5% | 12% | 65% |
| 1.0 (adopted) | 1.7 | 1.5 | 5 | 25% | 0% | 50% | 37% | 4% | 9% | 75% |
| 1.25 | 1.0 | 1.0 | 5 | 45% | 0% | 45% | 40% | 5% | 10% | 75% |

- **A tag describes the last 50 games, not the player for good.** 50% of the
  tags are shown again in the 50 games before; most of the rest point the same
  way and fall under the threshold. 1 of 68 turned into the opposite tag.
- **The main role is the largest source of change.** It is the same in both
  windows for 72% of these players. Among them, 60% of the tags are shown again
  and 4% are on the other side of average.
- **A shorter window does not hold better or worse:** between two consecutive
  25-game windows 57% of the tags are shown again. The window is chosen for
  eligibility, not for retest ([Games read](#games-read)).
- **Older games still describe the player.** Split a player's main-role games
  into four consecutive quarters: neighbouring quarters correlate at 0.68 on
  average over the signals, the first and last at 0.65.

**The comparison group fits.** A player's main-role games are scored against
everyone seen in that role, on or off their main role. The sampled players' own
main-role averages differ from that reference by 0.06 standard deviations on
average and by at most 0.21 (Control Wards, Top); 3 of the 49 signal-and-role
cells lie more than two standard errors from zero, where chance alone gives
about 2.

What a reliability of at least 0.70 and a strength of at least 1.0 mean if a
signal behaves exactly as measured, by player share and number of games:

| Player share | Games | Reliability | Players shown one end of the tag | Shown players truly more than 0.5 SD from the average | Shown players truly on the other side |
| --- | --- | --- | --- | --- | --- |
| 0.45 | 15 | 0.92 | 15% | 99% | 0.0% |
| 0.45 | 35 | 0.97 | 15% | 100% | 0.0% |
| 0.20 | 15 | 0.79 | 13% | 95% | 0.3% |
| 0.20 | 35 | 0.90 | 15% | 99% | 0.0% |
| 0.10 | 21 | 0.70 | 12% | 93% | 1.1% |
| 0.10 | 35 | 0.80 | 13% | 96% | 0.3% |

With per-role constants a signal's tags are no longer handed out by role. Share
of sampled players with either tag of a signal, by main role:

| Signal | Top | Jungle | Middle | Bottom | Support |
| --- | --- | --- | --- | --- | --- |
| Control Wards | 5% | 11% | 14% | 10% | 36% |
| Ward Placing | 26% | 34% | 25% | 33% | 36% |
| Ward Clearing | 15% | 30% | 6% | 25% | 26% |
| Farming | 26% | 27% | 25% | 25% | – |
| Damage Share | 23% | 0% | 14% | 23% | 24% |
| Damage Taken Share | 36% | 27% | 27% | 29% | 32% |
| Death Share | 23% | 25% | 18% | 13% | 26% |
| Objective Share | 10% | 18% | 20% | 8% | 18% |
| Early Fights | 21% | 0% | 12% | 0% | 0% |
| Kill Participation | 3% | 0% | 0% | 0% | 4% |

A zero is a signal that is not yet eligible for that role in a 25-game window;
the games it needs are listed under [Which tags are
shown](#which-tags-are-shown). What is left of the role differences is skew:
outside Support most players buy no control ward at all, so the only way to
stand out there is to buy many, and the "less" tag cannot be reached ([Signals
and tags](#signals-and-tags)). Compare the legacy ranges in the
[inventory](#legacy-tag-inventory-and-verdicts), where one tag covers almost no
player of one role and almost every player of another.

## Playstyle model 2.0

Model `2.0` replaces every legacy rule. It is a pure function of three inputs:
the player's stored ranked games, the player's last stored rank, and the
[reference values](playstyle-model-reference.json). The same inputs always give
the same card.

### Games read

| Rule | Value | Basis |
| --- | --- | --- |
| Queue | Ranked Solo/Duo (queue 420) | The only queue sampled. No rule is made for a queue that was not measured. |
| Skipped games | Remakes, games shorter than 10 minutes, games without one of the five positions | The reference values were built without them (4.1% of the sampled games). |
| Window | The newest 50 remaining games that started in the last 180 days | The main role holds 71% of a player's games at the median. At 25 games (18 on the main role) 38 of the 49 signal-and-role cells are eligible, at 50 games (35) 47, at 100 games (71) 49. Fifty is where nearly every signal can be scored, and for an active player it is about a month of play (28 days at the median of the long histories). The 180-day limit keeps a returning player's old season out. |
| Minimum | 20 games in the window | Below it the card shows [Not enough games](#card-display-contract). At 20 games (14 on the main role) 32 of the 49 cells are eligible; below that, fewer than half the catalog can be scored. |
| Main role | The role with the most games in the window; the newest game breaks a tie | [Finding 5](#finding-5-most-numbers-need-many-games-and-some-never-repeat): how much players differ depends on the role. The tags describe the player's main-role games. |
| Rank band | The tier of the player's newest Solo/Duo snapshot in `core.player_leagues`: Iron–Bronze, Silver–Gold, Platinum–Emerald, Diamond and above | [Finding 2](#finding-2-rank-moves-farming-and-vision-so-the-comparison-needs-a-rank-band). |
| No stored rank | Silver–Gold, and the card says so | The band of the median ranked player; the cost is in Finding 2. |

### Scoring a signal

A signal is one number per game. For a main-role game *g* of a player in role
*r* and band *b*:

```text
z(g) = clip( (x(g) - mean[r, b]) / sd[r, b], -3, +3 )
```

Over the *n* main-role games of the window that have the signal:

```text
mean_z      = average of z(g)
reliability = n * icc[r] / (1 + (n - 1) * icc[r])
strength    = reliability * mean_z / between_player_sd[r]
```

- `mean`, `sd`, `icc` and `between_player_sd` are the measured [reference
  values](playstyle-model-reference.json), one set per signal and role.
- `reliability` is the Spearman–Brown reliability of an *n*-game average: the
  part of it that is the player.
- `reliability * mean_z` is Kelley's estimate of the player's true average: the
  observed average pulled toward the peer average by exactly as much as it is
  unreliable. Twelve lucky games move it less than forty steady ones.
- Dividing by `between_player_sd` expresses the estimate in standard deviations
  of real differences between players of that role. A strength of +1.0 reads
  "one standard deviation above comparable players", roughly the top sixth.

Apart from the ±3 clip, nothing in the formula is chosen by hand. The two
thresholds of the next section are the choices, and [Finding
8](#finding-8-what-the-rule-produces) shows what each one costs.

### Signals and tags

| Signal | Value per game | "More" tag | "Less" tag | Question it answers |
| --- | --- | --- | --- | --- |
| **Control Wards** | Control wards bought ÷ game minutes | Control Warder | No Control Wards | Does the player pay for vision? |
| **Ward Placing** | Wards placed ÷ game minutes | Warden | Rarely Wards | Does the player use their wards? |
| **Ward Clearing** | Wards destroyed ÷ game minutes | Ward Hunter | Leaves Wards Up | Does the player deny enemy vision? |
| **Farming** | Minions and monsters killed ÷ game minutes | Strong Farmer | Weak Farmer | How much income does the player take from minions and camps? Not scored for supports. |
| **Damage Share** | Damage to champions ÷ the team's | Heavy Hitter | Light Hitter | How much of the team's damage comes from this player? |
| **Damage Taken Share** | Damage taken ÷ the team's | Front Line | Back Line | Does the player stand in front or behind? |
| **Death Share** | Deaths ÷ the team's deaths | Dies Often | Hard to Kill | How many of the team's deaths are this player's? |
| **Objective Share** | Damage to objectives ÷ the team's | Objective Focus | Skips Objectives | Does the player hit turrets and epic monsters? |
| **Early Fights** | Riot's early-game takedown count | Early Fighter | Slow Starter | Does the player fight early? |
| **Kill Participation** | (Kills + assists) ÷ the team's kills | Team Player | Solo Player | Is the player where the kills happen? |

A game without the signal is skipped for it: a team with no kills has no kill
participation, and `takedownsFirstXMinutes` is missing from some games. All
inputs are columns or `advanced_stats` fields the application already stores.

**A floor under the "less" tags.** No signal can go below zero, so a "less" tag
can be reached only where the peer average lies far enough above zero. For every
signal, role and rank band, the strength of a player whose value is zero in all
50 games of a window was computed from the reference values. It is −1.0 or lower
everywhere except for Control Wards in the Top, Jungle, Middle and Bottom roles,
where it ends between −0.42 and −0.99 in every band. A value of zero is simply
typical there: 61% to 81% of the reference games in those roles are games
without a control ward purchase, against 24% for Support, and a rule about
standing out has nothing to say about it. **No Control Wards is therefore a tag
only a Support player can get.** In the sample, 9 Support players and no other
player hold it.

**Tooltips.** The legacy tooltip stated one average ("Averages 6.2 CS per
minute."). The refined tooltip adds what it was compared with and how much data
stands behind it:

```text
Strong Farmer
7.4 CS per minute over 31 Middle games.
Silver–Gold Middle players average 6.3.
```

The first number is the player's plain average over the main-role games. The
second is the reference mean of the same role and band (for a per-minute signal
shown per game, multiplied by the player's average game length). Shares are
shown as percentages.

### Which tags are shown

1. A tag is **eligible** when the signal's reliability is at least 0.70 and the
   player has at least 8 main-role games, the smallest sample the constants were
   measured on.
2. An eligible tag **qualifies** when the strength is at least 1.0 in its
   direction: +1.0 or more for the "more" tag, −1.0 or less for the "less" tag.
3. Qualifying tags are ordered by absolute strength, strongest first; the order
   of the catalog breaks a tie.
4. At most six are shown.

**Why 0.70.** It is the conventional floor for an acceptable measurement in
research use (Nunnally, *Psychometric Theory*, 1978). The 0.90 asked of scores
that decide something about a person is out of reach for most of what a match
records: at the 35 main-role games that a 50-game window typically holds, 22 of
the 49 signal-and-role cells reach 0.90 and 47 reach 0.70. A tag is a
description, and the strength formula already discounts an unreliable average,
so the research floor is used. Below it, more than 30% of the differences
between players' averages are luck. Games needed on the main role before a
signal is eligible:

| Signal | Top | Jungle | Middle | Bottom | Support |
| --- | --- | --- | --- | --- | --- |
| Control Wards | 8 | 8 | 8 | 8 | 8 |
| Ward Placing | 8 | 8 | 8 | 8 | 8 |
| Ward Clearing | 16 | 8 | 18 | 13 | 8 |
| Farming | 8 | 8 | 8 | 8 | – |
| Damage Share | 12 | 24 | 15 | 11 | 8 |
| Damage Taken Share | 8 | 8 | 8 | 8 | 8 |
| Death Share | 10 | 11 | 12 | 16 | 11 |
| Objective Share | 22 | 15 | 11 | 22 | 10 |
| Early Fights | 13 | 37 | 16 | 35 | 26 |
| Kill Participation | 21 | 41 | 22 | 32 | 24 |

**Why 1.0.** A strength of 1.0 is one standard deviation of real differences
between players of the role: the tag reads "more than about five in six
comparable players". The retest gives the threshold its shape. Of the tags shown
at 0.75, 65% still have a strength of at least 0.5 in the other 50 games; at
1.0, 75%; at 1.25, 75%. Raising the bar from 0.75 to 1.0 buys tags that last;
raising it further buys nothing and leaves 45% of players without a tag. The
price of 1.0 is that 25% of the long-history players get no tag (15% of the
25-game sample), against 5% at 0.75. With 40 players behind the retest, a
difference of ten points is an indication, not a proof. The owner chose 1.0 over
the alternative of 0.75 ("more than about three in four"). A later change of the
threshold touches nothing else in the model and is a new model version.

### Top row

All four fields are computed on the same window as the tags.

| Field | Value | Secondary line | Rule |
| --- | --- | --- | --- |
| `MAIN ROLE` | Most played role | Share of the window's games, "62% of games" | The newest game breaks a tie. This is the role the tags describe. |
| `MAIN CHAMPION` | Most played champion, all roles | Games on it, "17 games" | The newest game breaks a tie. |
| `HIGHEST WR ROLE` | The role with the highest win rate among roles with at least 10 games | Win rate and record, "58% · 7W 5L" | More games, then the role's order, break a tie. No role with 10 games: a dash. |
| `HIGHEST WR CHAMPION` | The champion with the highest win rate among champions with at least 10 games | Win rate and record, "64% · 9W 5L" | More games, then the name, break a tie. No champion with 10 games: a dash and "No champion with 10+ games". |

- **Main role and main champion are orientation, not findings.** They repeat the
  first rows of Role Performance and Top Champions, which is acceptable here
  because they say what the tags describe. In 25 games the main role holds 71%
  of a player's games at the median and the main champion 35%, over 9 different
  champions.
- **The labels say `HIGHEST WR`, not `BEST`,** because that is what the field is
  ([Finding 7](#finding-7-win-rate-cannot-name-a-best-role-or-champion)). The
  record beside the percentage lets the reader judge the sample.
- **10 games** is a fifth of the window. With a minimum of 5 the champion pick
  is the same in the other 50 games for 15% of players; from 8 up it settles
  between 44% and 48% and does not improve further. 10 is the round value on
  that plateau, and it keeps the sampling error of the win rate shown at 16
  points or less. The price is in the same table: 20% of players have no
  champion that qualifies, and for 75% of the others the field names the main
  champion again, with its record. For roles the pick repeats for 65% and is the
  main role for 75%.
- **Not chosen:** dropping the two win-rate fields. The evidence does not need
  them, and the owner kept them under the literal label. What a 50-game window
  does measure well about a champion pool is its width (the number of champions
  played repeats between windows at r = 0.88), which a later version could show.

<!-- GENERATED:END -->

## Card display contract

The card LGA-34 builds on Player Overview:

```text
{lucide activity} Playstyle                               Updated 24m ago
Last 50 ranked games · tags from 31 Middle games vs Silver–Gold Middle players

MAIN ROLE       MAIN CHAMPION     HIGHEST WR ROLE     HIGHEST WR CHAMPION
Middle          Xerath            Support             Vel'Koz
62% of games    17 games          58% · 7W 5L         64% · 9W 5L

[Control Warder] [Strong Farmer] [Hard to Kill] [Back Line]
```

| Element | Contract |
| --- | --- |
| **Header** | Lucide `activity` icon and the title **Playstyle** at the standard 16px card title size, like the other profile cards. |
| **Freshness** | The shared `UpdatedStamp`, fed by the player's `match_synced_at`. The card is computed from stored matches when it is read, so the match sync is its only source of age. |
| **Context line** | One muted line that names the sample and the comparison group: the games read, the main-role games the tags are computed from, and the role and rank band they are compared with. When no rank is stored it ends "(no rank stored)". |
| **Top row** | Four fields in one row, each a small uppercase label, a value and one secondary line, as defined in [Top row](#top-row). A field without a value shows a dash and its reason as the secondary line. |
| **Tags** | The tags [selected by the model](#which-tags-are-shown), strongest first, at most six. The tag area always reserves the height of two rows, so the card is the same height with no tag and with six. |
| **Tooltips** | Every tag explains itself on hover and on keyboard focus with the sentence defined in [Signals and tags](#signals-and-tags): the player's value, the number of games behind it, and the typical value it was compared with. |
| **Tag style** | Two neutral styles, one for "more than peers" and one for "less than peers". No green or red: the retained signals barely move with winning ([Finding 4](#finding-4-some-numbers-are-the-result-of-the-game)), so they say how a player plays, not how well. |
| **No tag qualifies** | The tag area shows one muted line, "No stand-out tendencies: close to typical in every measured signal." This is a result, not an error. |
| **Removed** | The Win Rate and Average KDA tiles, the sentence "Deep dive into player behavior patterns, role preferences, and playstyle characteristics.", the Update button, and `Last Playstyle Analysis` (already gone from the Player Card; LGA-34 removes the field from the player API). |

**Two rows, measured.** The twenty labels were rendered in the application's
font and badge style (12px Montserrat semibold, 22px tall, 71 to 131px wide). In
a half-width card at a 1280px viewport, the narrowest supported placement (454px
of content width), the seven widest labels that can appear together still fit
two rows and eight do not. A cap of six therefore holds in either placement and
leaves room for a label the owner renames to something longer. In a full-width
card all ten tags a player can have at once fit two rows. Where the card sits on
the page is LGA-34's proposal under the page layout rule; the phone layout lets
the tags wrap, because the two-row rule is a desktop rule.

**States.** The card always renders one of these, at the same height:

| State | When | What the card shows |
| --- | --- | --- |
| Result | At least 20 qualifying games, at least 8 of them on the main role | Context line, top row and tags, or the no-tag line. |
| Not enough games on one role | At least 20 qualifying games, fewer than 8 on the main role | Context line and top row. The tag area reads "Not enough games on one role for tags: 6 of 8 as Middle." |
| Not enough games | Fewer than 20 qualifying games in the last 180 days | "Not enough ranked games: 12 of 20 Ranked Solo/Duo games in the last 180 days." No top row and no tags: a main champion from six games would look like a finding. |
| Loading | The request is in flight | A skeleton in the loaded geometry. |
| Error | The request failed | A card-level message. The other Player Overview cards are unaffected. |

There is no stale state of its own: a result cannot be older than the matches it
is computed from, and their age is what the freshness stamp shows.

## Versioning and stored results

- **The model has a version.** `2.0` is this document's model. The major number
  changes when a signal, a formula, a threshold or the selection rule changes;
  the minor number changes when only the reference values are refreshed. Either
  change can move a tag, so both are new versions.
- **Every response names its version**, together with the facts a reader needs
  to interpret it: the number of games read, the first and last game time, and
  the rank band used.
- **Version 2 results are not stored.** They are computed from stored matches on
  each read, as Top Champions and Role Performance already are. A result that is
  never stored cannot be shown later under a newer model, which is the strongest
  form of the rule that historical results must not appear to come from a newer
  model. The cost is one query per request over the participants of at most 50
  matches.
- **Legacy results are version 1 and stay version 1.** The rows in
  `core.playstyle_analyses` carry no version because nothing but the legacy
  model ever wrote them. Version 2 never reads them, and no legacy tag is mapped
  to a version 2 tag: a legacy "Warden" is a raw count over mixed queues, a
  version 2 "Warden" is a role- and rank-relative rate, and equal names do not
  make them the same measurement.
- **LGA-34 retires the legacy path:** the `playstyle_analysis` endpoints and tag
  engine, the write to `players.last_playstyle_analysis`, and the write to
  `matches.fully_analyzed`. Dropping the table and the column is an Alembic
  revision, which waits for the owner's approval like every schema change.
- **If a later version does store results** (for a history view, for example),
  each row stores the model version that produced it, and a row whose version
  differs from the running model is labelled with its own version and never
  rendered as current.
- **Client cache.** The query key holds the PUUID and the model version, so a
  deploy that changes the model cannot show a cached result of the old one.

## Future Player Overview modules

A module earns a place when it answers a question no current card answers and
the sample shows that its numbers describe the player. Each candidate was
checked against the same evidence as the tags.

| Module | Question it answers | Data | Minimum sample | Overlap | Verdict |
| --- | --- | --- | --- | --- | --- |
| **Rank context** | "What do players one band above me do differently in my role?" | Stored participant columns and the reference values. | 20 games in the role. | None. | **Best candidate.** Farming, ward clearing and control wards are the signals that climb with rank ([Finding 2](#finding-2-rank-moves-farming-and-vision-so-the-comparison-needs-a-rank-band)), and farming and control wards are also among the most repeatable. |
| **Vision profile** | "Where does my vision come from: wards placed, control wards, wards cleared?" | Stored participant columns. | 20 games. | The three vision tags. | Possible later. It would show the size of all three signals, where the tags show only the stand-outs. |
| **Laning and economy** | "Am I ahead after the lane?" | Riot's challenge fields in `advanced_stats`. | 20 lane games. | Farming tag; average CS on Recent Performance. | Not yet. Gold and CS leads over the lane opponent mostly follow the result of the game ([Finding 4](#finding-4-some-numbers-are-the-result-of-the-game)). |
| **Combat profile** | "What is my part in fights: damage, soaking, dying?" | Stored participant columns. | 20 to 30 games. | Four tags. | Not yet. The same signals as the tags, and about half of the damage-taken signal is champion choice ([Finding 3](#finding-3-some-numbers-are-the-champion-not-the-player)). |
| **Consistency** | "Do I play the same game every time?" | Game-to-game spread of the signals. | Not established. | None. | Needs its own study. In 25 games the spread itself repeated only weakly (split-half correlations between −0.03 and 0.43). |
| **Objective contribution** | "Do I show up for dragons and Baron?" | Challenge fields and team objectives. | About 35 games. | Objective Share tag. | No. Presence at epic monsters is a team outcome and barely repeats per player; Objective Share already covers the player's own part. |
| **Recent-form trends** | "Am I getting better?" | Stored participant columns. | See verdict. | Recent Performance. | No new module. Ten games cannot separate a trend from noise for most signals ([Finding 5](#finding-5-most-numbers-need-many-games-and-some-never-repeat)); the existing card already covers the question. |
| **Side preference** | "Do I win more on one side?" | Stored team side. | – | None. | No. The split does not repeat ([legacy inventory](#legacy-tag-inventory-and-verdicts)). |

**Decision for LGA-34:** the Playstyle card only ([approval
record](#approval-record)). Rank context is the module to consider next, as its
own ticket.

## Limits and re-verification

- **One region, one collection day.** The sample is EUNE Ranked Solo/Duo as of
  23 December 2026, and 94% of its games were played on the five patches before
  that day (16.20 to 16.24). Other regions and queues were not measured.
- **The reference values age.** They hold for the patches sampled. A change to
  wards, minion gold or game length moves the per-minute signals; the team-share
  signals are safer, because a share is relative by construction. Re-verify
  after a season start or any patch that changes vision or lane economy, and
  publish the result as a new minor version.
- **Re-verification needs a new sample.** The owner's installation stores games
  of the players it tracks, which covers a few rank bands, not all four. The
  [method](#method) is the specification for a refresh. The research scripts
  were not committed: they depend on pandas and scipy, which the backend does
  not use.
- **Champion choice is part of the tags.** Signals whose player differences are
  mostly champion choice were removed, but a player who picks tanks will still
  read "Front Line". Scoring against a champion-specific reference would need
  thousands of reference cells and was not attempted.
- **Riot does not document `takedownsFirstXMinutes`.** The Early Fights signal
  uses the field as a relative measure only; the tooltip calls it "early
  takedowns" and names no minute mark.
- **The per-role constants rest on small groups.** Each one comes from 38 to 50
  players who main that role, on 25-game windows of the last 60 days. Their 90%
  intervals are in the reference values. A constant that is off moves how easily
  a tag is earned in that role, not which way it points. The 40 long histories
  check the rule at the model's 50-game window.
- **A fixed quota per tier.** The seed players were drawn by quota, not in
  proportion to the ranked population (Diamond and above are 4.6% of ranked
  players and 28% of the sample), so the constants weigh a Master player more
  than their numbers would. The reference means are per band and are not
  affected.

## Approval record

The owner reviewed the evidence and the eight decisions below on 2026-12-23 and
approved every recommendation (LGA-33). A later change to one of them is a new
owner decision, recorded here, and a new model version where
[Versioning](#versioning-and-stored-results) says so.

| # | Decision | Approved | Not chosen |
| --- | --- | --- | --- |
| 1 | Tag catalog | Remove all 56 legacy tags, Potion Lover included; adopt the ten signals and twenty tags in [Signals and tags](#signals-and-tags). | Keeping Potion Lover as a novelty tag. |
| 2 | Damage Taken Share | Keep Front Line and Back Line although the signal is about half champion choice ([Finding 3](#finding-3-some-numbers-are-the-champion-not-the-player)). | Dropping the signal and shipping nine. |
| 3 | Selection rule | Tags are scored on main-role games against the same role and rank band; reliability at least 0.70, strength at least 1.0, at most six tags ([Which tags are shown](#which-tags-are-shown)). | Strength at least 0.75: about one more tag per player and fewer cards without a tag. |
| 4 | Games read | Ranked Solo/Duo only, the newest 50 games of the last 180 days, at least 20, and at least 8 on the main role for tags. | – |
| 5 | Top row | `MAIN ROLE`, `MAIN CHAMPION`, `HIGHEST WR ROLE`, `HIGHEST WR CHAMPION` with a minimum of 10 games; no `BEST` wording ([Top row](#top-row)). | Dropping the two win-rate fields. |
| 6 | Labels and tooltips | The copy in [Signals and tags](#signals-and-tags). Renaming a label does not change the model. | – |
| 7 | Storage | Compute on read; store nothing; retire the legacy path in LGA-34. | – |
| 8 | Further modules in LGA-34 | None. | – |

**Noted after the approval.** The independent review of this document found
that, with the measured reference values, No Control Wards cannot be reached
outside the Support role ([Signals and tags](#signals-and-tags)). The rule and
the catalog are as approved, and the card behaves the same however the tag is
described; decision 1 is to be read with this consequence.
