"""Matchmaking analysis service for analyzing League of Legends matchmaking fairness.

Averages ally against enemy winrates and ranks over the analyzed player's last
N ranked matches (N and an optional end date are run params). Each spine match
anchors its participants' samples; the DB is read before the Riot API.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, override

import structlog
from sqlalchemy import (
    ColumnElement,
    Insert,
    and_,
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from structlog import contextvars as structlog_contextvars

from app.core.database import db_manager
from app.core.db_session import rollback_quietly
from app.core.enums import Division, Tier
from app.core.riot_api.client import RiotAPIClient
from app.core.riot_api.constants import (
    RANKED_SOLO_QUEUE_ID,
    RANKED_SOLO_QUEUE_TYPE,
    Platform,
    Region,
    get_region_by_platform,
    normalize_platform,
)
from app.core.riot_api.errors import (
    AuthenticationError,
    ForbiddenError,
    RiotAPIError,
)
from app.core.riot_api.models import LeagueEntryDTO, MatchDTO
from app.core.riot_api.scoped_client import tracked_riot_client
from app.core.runs import (
    active_run_filter,
    commit_new_run,
    guarded_run_update,
)
from app.features.jobs.maintenance import ensure_riot_writer_maintenance_is_inactive
from app.features.matches.match_persistence import (
    fully_analyzed_match_ids,
    upsert_match,
)
from app.features.matches.models import Match
from app.features.matches.participants import MatchParticipant
from app.features.players.leagues import (
    PlayerLeague,
    league_snapshot_matches,
    solo_duo_league_entry,
)
from app.features.players.models import Player

from .errors import MatchmakingAnalysisRuntimeError
from .models import MatchmakingAnalysis, ParticipantSampleJSON, RankBasis
from .models import MatchmakingAnalysisResultsJSON as MatchmakingAnalysisResultsJSON
from .ranks import (
    UNRANKED,
    duo_partner_puuids,
    player_rank_map,
    rank_value,
    summarize_ranks,
)
from .rate_limit import MAX_RATE_LIMIT_WAIT as MAX_RATE_LIMIT_WAIT
from .rate_limit import RateLimitRetryMixin
from .schemas import (
    ACTIVE_ANALYSIS_STATUSES,
    MatchmakingAnalysisHistoryItem,
    MatchmakingAnalysisHistoryResponse,
    MatchmakingAnalysisParams,
    MatchmakingAnalysisResponse,
    MatchmakingErrorCode,
)
from .statistics import (
    PlayerPerformance,
    SideSamples,
    SpineMatchStats,
    build_completion_results,
    player_performance_from_rows,
)
from .statistics import side_performance as side_performance
from .statistics import trimmed_mean as trimmed_mean
from .worker_lease import hold_run_lease, run_lease_is_held

logger = structlog.get_logger(__name__)

MATCHES_FOR_WINRATE = 10
# Absolute floor, deliberately below the smallest selectable spine size: a
# backdated run that finds only part of its requested window must still
# complete, or comparing against a month ago fails exactly when it matters.
MIN_MATCHES_FLOOR = 5

# A win rate whose own Riot reads failed (5xx, timeout, exhausted 429 -- not a
# 404) is kept only over at least this many matches. The spine match is always
# stored, so the fallback sample was often that one game: 0% or 100%.
MIN_WINRATE_SAMPLE_AFTER_FAILED_FETCH = 5
# Above this share of such participants the run fails as retryable instead of
# completing. At or below it, it completes and persists the count.
MAX_DEGRADED_PLAYER_SHARE = 0.10

# How close a stored league snapshot must sit to the run's reference time to be
# reused instead of fetched: the last day for latest runs, two weeks around the
# chosen day for backdated ones, where a period snapshot beats today's rank.
RANK_SNAPSHOT_MAX_AGE = timedelta(hours=24)
HISTORICAL_RANK_WINDOW = timedelta(days=14)


def match_v5_max_requests(spine_size: int) -> int:
    """MATCH-V5 calls with an empty database, all on the regional host.

    The spine ID list, one match-ID list per other player, one detail per spine
    match, and each other player's sample details: their last matches before
    the spine match, which is never part of its own sample (LGA-140).
    """
    others = spine_size * 9
    return (1 + others) + spine_size + others * MATCHES_FOR_WINRATE


def league_v4_max_requests(spine_size: int) -> int:
    """LEAGUE-V4 calls with an empty database: one per unique player, on the
    platform host, whose application limit is separate from MATCH-V5's."""
    return spine_size * 9 + 1


def theoretical_max_requests(spine_size: int) -> int:
    """Request maximum with an empty database, as a function of spine size."""
    return match_v5_max_requests(spine_size) + league_v4_max_requests(spine_size)


@dataclass(frozen=True)
class SpineAnchor:
    """The spine match a participant is sampled at.

    Their sample is their last ranked matches up to `end_time_seconds`, the
    spine match itself left out: it is the game being judged, and counting it
    put the analyzed player's own result into every participant's win rate.
    """

    match_id: str
    end_time_seconds: int


@dataclass(frozen=True)
class RunningAnalysis:
    """Process-local handle for one persisted analysis run."""

    created_at: datetime
    task: asyncio.Task[None]


# Keyed by account and player together. Keyed by player alone, one account's
# worker was the only worker that could exist for a lobby, so a second account
# asking was silently handed the first one's run.
_running_analyses: dict[tuple[int, str], RunningAnalysis] = {}


def _team_id_for_player(
    participants: list[tuple[str, int]], analysis_puuid: str
) -> int | None:
    for p_puuid, team_id in participants:
        if p_puuid == analysis_puuid:
            return team_id
    return None


def _untracked_snapshot_insert(p_puuid: str, solo_entry: LeagueEntryDTO) -> Insert:
    """An INSERT whose tracked-player guard the database evaluates at insert
    time -- a Python-side check can go stale before the commit lands."""
    untracked = ~(
        select(Player.puuid)
        .where(Player.puuid == p_puuid, Player.is_tracked_by_anyone)
        .exists()
    )
    return insert(PlayerLeague).from_select(
        ["puuid", "queue_type", "tier", "rank", "league_points", "wins", "losses"],
        select(
            literal(p_puuid),
            literal(solo_entry.queue_type),
            literal(solo_entry.tier.value),
            literal(solo_entry.rank.value),
            literal(solo_entry.league_points),
            literal(solo_entry.wins),
            literal(solo_entry.losses),
        ).where(untracked),
    )


class MatchmakingAnalysisService(RateLimitRetryMixin):
    """Service for analyzing matchmaking fairness.

    Composes `RateLimitRetryMixin`, so every Riot call this service makes runs
    under the shared rate-limit wait/retry policy from `rate_limit.py`.
    """

    @override
    def _active_run_where(
        self, puuid: str, created_at: datetime
    ) -> ColumnElement[bool]:
        """The WHERE clause naming one exact active run of this account's.

        Every cancel/progress/finalize path targets a run by this same triple;
        spelling it once keeps the paths from drifting apart.
        """
        return active_run_filter(
            MatchmakingAnalysis,
            ACTIVE_ANALYSIS_STATUSES,
            self.user_id,
            puuid,
            created_at,
        )

    def _one_run_where(self, puuid: str, created_at: datetime) -> ColumnElement[bool]:
        """The WHERE clause naming one of this account's runs by identity.

        `created_at` is handed out by the status and history endpoints, so it
        identifies a run but proves nothing about who may act on it.
        """
        return and_(
            MatchmakingAnalysis.user_id == self.user_id,
            MatchmakingAnalysis.puuid == puuid,
            MatchmakingAnalysis.created_at == created_at,
        )

    def _completed_run_where(self, puuid: str) -> ColumnElement[bool]:
        """This account's runs for a player that finished and kept results.

        "Completed" without the results check is a lie the history and latest
        endpoints must not tell separately.
        """
        return and_(
            MatchmakingAnalysis.user_id == self.user_id,
            MatchmakingAnalysis.puuid == puuid,
            MatchmakingAnalysis.status == "completed",
            MatchmakingAnalysis.results.isnot(None),
        )

    def __init__(
        self, db: AsyncSession, riot_client: RiotAPIClient | None, user_id: int
    ):
        self.db = db
        # None on the request-scoped instance (see `get_matchmaking_service`):
        # only the background instance, built with its own tracked client,
        # ever reaches Riot.
        self.riot_client = riot_client
        # The account this service answers for: every run WHERE clause is keyed
        # on it, not on the player alone.
        self.user_id = user_id
        self.requests_saved: int = 0
        self.api_calls_made: int = 0  # Track actual API calls for savings calculation
        self.matches_analyzed: int = 0
        # Optional Riot reads that failed rather than found nothing; the retry
        # policy counts them and `_sample_participant` attributes them.
        self.optional_fetch_failures: int = 0
        self._degraded_players: set[str] = set()
        # MATCH-V5 route of the run, from the analysed player's stored
        # platform. Never the client's default: a call on the wrong route is
        # answered, not refused.
        self._region: Region | None = None
        self._is_waiting_for_rate_limit: bool = False
        self._current_analysis_puuid: str | None = None
        self._current_analysis_created_at: datetime | None = None
        self._winrate_cache: dict[str, float | None] = {}
        # The exact matches each player's winrate counted, so the Recent Form
        # read describes the same sample the figure beside it does.
        self._winrate_sample_ids: dict[str, list[str]] = {}
        self._performance_cache: dict[str, PlayerPerformance | None] = {}
        # Run parameters; the worker re-reads them from the run row so a
        # resumed run keeps the values it was started with.
        self.match_count: int = MatchmakingAnalysisParams().match_count
        self.end_date: date | None = None
        # Rank state, keyed like the winrate cache. `None` in `_rank_values`
        # means unranked or unreadable; the tier bucket then says UNRANKED.
        self._rank_values: dict[str, int | None] = {}
        self._rank_tiers: dict[str, str] = {}
        # Which freshness counter each read rank went into, so a persisted
        # participant sample can restore the same count.
        self._rank_bases: dict[str, RankBasis] = {}
        self._ally_rank_puuids: set[str] = set()
        self._enemy_rank_puuids: set[str] = set()
        self._rank_period_accurate: int = 0
        self._rank_current_day: int = 0

    # ================================================================
    # Public API
    # ================================================================

    async def start_analysis(
        self,
        puuid: str,
        params: MatchmakingAnalysisParams | None = None,
    ) -> MatchmakingAnalysisResponse:
        """Create or attach to one active analysis and return immediately.

        On attach the existing run's persisted params win over the request's:
        the response carries them so the client shows what is actually
        running, not what the form last said.
        """
        await ensure_riot_writer_maintenance_is_inactive(self.db)

        running = _running_analyses.get((self.user_id, puuid))
        if running and running.task.done():
            _running_analyses.pop((self.user_id, puuid), None)

        existing = await self._get_active_analysis(puuid)
        if existing:
            logger.info("Attaching to active analysis", puuid=puuid)
            await self._resume_unless_running(puuid, existing.created_at)
            return MatchmakingAnalysisResponse.model_validate(existing)

        now = datetime.now(UTC)
        analysis = MatchmakingAnalysis(
            user_id=self.user_id,
            puuid=puuid,
            created_at=now,
            status="pending",
            puuid_progress={},
            params=(params or MatchmakingAnalysisParams()).model_dump(mode="json"),
        )
        conflict = await commit_new_run(self.db, analysis)
        if conflict is None:
            await self.db.refresh(analysis)
        else:
            existing = await self._get_active_analysis(puuid)
            if not existing:
                # `commit_new_run` returns the IntegrityError rather than
                # raising it, so no exception is in flight here and a bare
                # `raise` would not surface the constraint that failed.
                raise conflict
            logger.info("Attached after concurrent start", puuid=puuid)
            await self._resume_unless_running(puuid, existing.created_at)
            return MatchmakingAnalysisResponse.model_validate(existing)

        logger.info("Created new matchmaking analysis", puuid=puuid, created_at=now)
        self._ensure_background_task(puuid, now)
        return MatchmakingAnalysisResponse.model_validate(analysis)

    async def cancel_analysis(self, puuid: str, created_at: datetime) -> bool:
        """Cancel the exact active run while retaining its terminal record."""
        result = await self.db.execute(
            select(MatchmakingAnalysis).where(self._active_run_where(puuid, created_at))
        )
        if result.scalar_one_or_none() is None:
            return False

        await self.db.execute(
            update(MatchmakingAnalysis)
            .where(self._active_run_where(puuid, created_at))
            .values(
                status="cancelled",
                completed_at=datetime.now(UTC),
                error_code=None,
                error_message=None,
                rate_limit_reset_at=None,
                participant_samples=None,
            )
        )
        await self.db.commit()

        running = _running_analyses.get((self.user_id, puuid))
        if running and running.created_at == created_at and not running.task.done():
            running.task.cancel()
            try:
                await running.task
            except asyncio.CancelledError:
                pass
            except Exception as await_error:
                logger.warning(
                    "matchmaking_analysis_cancel_await_failed",
                    puuid=puuid,
                    error_type=type(await_error).__name__,
                )
        logger.info("Analysis cancelled", puuid=puuid, created_at=created_at)
        return True

    async def get_latest_completed_analysis(
        self, puuid: str
    ) -> MatchmakingAnalysisResponse | None:
        """Get the latest completed analysis for a player (excluding errors)."""
        result = await self.db.execute(
            select(MatchmakingAnalysis)
            .where(self._completed_run_where(puuid))
            .order_by(MatchmakingAnalysis.created_at.desc())
            .limit(1)
        )
        analysis = result.scalar_one_or_none()
        if not analysis:
            return None
        return MatchmakingAnalysisResponse.model_validate(analysis)

    async def get_latest_analysis(
        self, puuid: str
    ) -> MatchmakingAnalysisResponse | None:
        """Get the latest analysis for a player."""
        result = await self.db.execute(
            select(MatchmakingAnalysis)
            .where(
                MatchmakingAnalysis.user_id == self.user_id,
                MatchmakingAnalysis.puuid == puuid,
            )
            .order_by(MatchmakingAnalysis.created_at.desc())
            .limit(1)
        )
        analysis = result.scalar_one_or_none()
        if not analysis:
            return None
        return MatchmakingAnalysisResponse.model_validate(analysis)

    async def get_analysis_status(
        self, puuid: str, created_at: datetime
    ) -> MatchmakingAnalysisResponse | None:
        """Get status of a specific analysis, re-arming one left without a worker."""
        result = await self.db.execute(
            select(MatchmakingAnalysis).where(self._one_run_where(puuid, created_at))
        )
        analysis = result.scalar_one_or_none()
        if not analysis:
            return None

        response = MatchmakingAnalysisResponse.model_validate(analysis)
        if response.status in ACTIVE_ANALYSIS_STATUSES:
            # Shutdown leaves the row active on the contract that a restart
            # resumes it, and this poll is the only caller left to honour it:
            # the UI hides Start, and startup recovery skips this table.
            await self._resume_unless_running(puuid, analysis.created_at)
        return response

    async def get_analysis_history(
        self, puuid: str, limit: int = 20
    ) -> MatchmakingAnalysisHistoryResponse:
        """Get history of completed analyses for a player."""
        result = await self.db.execute(
            select(MatchmakingAnalysis)
            .where(self._completed_run_where(puuid))
            .order_by(MatchmakingAnalysis.created_at.desc())
            .limit(limit)
        )
        analyses = result.scalars().all()
        items: list[MatchmakingAnalysisHistoryItem] = []
        for a in analyses:
            if a.results:
                items.append(
                    MatchmakingAnalysisHistoryItem(
                        created_at=a.created_at,
                        team_avg_winrate=a.results["team_avg_winrate"],
                        enemy_avg_winrate=a.results["enemy_avg_winrate"],
                        params=MatchmakingAnalysisParams.model_validate(a.params or {}),
                    )
                )
        return MatchmakingAnalysisHistoryResponse(items=items)

    async def delete_analysis(self, puuid: str, created_at: datetime) -> bool:
        """Delete a specific completed analysis record by puuid and created_at."""
        result = await self.db.execute(
            select(MatchmakingAnalysis).where(
                self._one_run_where(puuid, created_at),
                MatchmakingAnalysis.status == "completed",
            )
        )
        analysis = result.scalar_one_or_none()
        if not analysis:
            return False
        await self.db.delete(analysis)
        await self.db.commit()
        logger.info("analysis_deleted", puuid=puuid, created_at=str(created_at))
        return True

    async def _get_active_analysis(self, puuid: str) -> MatchmakingAnalysis | None:
        """Return the one persisted active analysis for a player, if present."""
        result = await self.db.execute(
            select(MatchmakingAnalysis)
            .where(
                MatchmakingAnalysis.user_id == self.user_id,
                MatchmakingAnalysis.puuid == puuid,
                MatchmakingAnalysis.status.in_(ACTIVE_ANALYSIS_STATUSES),
            )
            .order_by(MatchmakingAnalysis.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    def _has_live_local_worker(self, puuid: str, created_at: datetime) -> bool:
        running = _running_analyses.get((self.user_id, puuid))
        return bool(
            running and running.created_at == created_at and not running.task.done()
        )

    async def _resume_unless_running(self, puuid: str, created_at: datetime) -> None:
        """Start a worker for the active run unless a live one already owns it.

        The registry knows only this process's workers; the lease answers for
        every process, so a poll cannot start a second worker (LGA-129).
        """
        if self._has_live_local_worker(puuid, created_at):
            return
        if await run_lease_is_held(self.db, self.user_id, puuid, created_at):
            logger.info("matchmaking_worker_alive_elsewhere", puuid=puuid)
            return
        self._ensure_background_task(puuid, created_at)

    def _ensure_background_task(self, puuid: str, created_at: datetime) -> None:
        """Start the process-local worker once for the persisted active run."""
        if self._has_live_local_worker(puuid, created_at):
            return

        task = asyncio.create_task(self._run_analysis_background(puuid, created_at))
        _running_analyses[(self.user_id, puuid)] = RunningAnalysis(
            created_at=created_at,
            task=task,
        )

    # ================================================================
    # Background Analysis
    # ================================================================

    async def _run_analysis_background(self, puuid: str, created_at: datetime) -> None:
        """Run analysis in background, only while this worker holds the lease."""
        # Every log line below this point — the whole run, several call layers
        # deep — carries the run's identity without being handed it.
        structlog_contextvars.bind_contextvars(puuid=puuid, created_at=created_at)
        try:
            async with hold_run_lease(
                db_manager.engine, self.user_id, puuid, created_at
            ) as owned:
                if owned:
                    await self._run_leased_analysis(puuid, created_at)
                else:
                    logger.info("matchmaking_worker_alive_elsewhere")
        except asyncio.CancelledError:
            # Deliberately leaves the persisted row active: this also fires when
            # process shutdown cancels the task, and a restart is contracted to
            # resume with progress intact.
            logger.info("Background analysis task cancelled; persisted run left active")
            raise
        except Exception as e:
            # Only the lease itself reaches here: the run's own failures are
            # persisted below. The row stays active for the next poll.
            logger.error("matchmaking_worker_lease_failed", error_type=type(e).__name__)
        finally:
            running = _running_analyses.get((self.user_id, puuid))
            if running and running.task is asyncio.current_task():
                _running_analyses.pop((self.user_id, puuid), None)
            structlog_contextvars.clear_contextvars()

    async def _run_leased_analysis(self, puuid: str, created_at: datetime) -> None:
        """The worker's run with its own DB session; a failure is persisted."""
        try:
            async with (
                db_manager.get_session() as db,
                tracked_riot_client(db) as riot_client,
            ):
                service = MatchmakingAnalysisService(db, riot_client, self.user_id)
                await service._run_analysis(puuid, created_at)
        except Exception as e:
            logger.error(
                "Background analysis failed",
                error_type=type(e).__name__,
                exc_info=True,
            )
            await self._persist_background_failure(puuid, created_at, e)

    async def _persist_background_failure(
        self, puuid: str, created_at: datetime, error: Exception
    ) -> None:
        error_code, error_message = self._safe_failure_details(error)
        try:
            async with db_manager.get_session() as db:
                await ensure_riot_writer_maintenance_is_inactive(db)
                await db.execute(
                    update(MatchmakingAnalysis)
                    .where(self._active_run_where(puuid, created_at))
                    .values(
                        status="failed",
                        rate_limit_reset_at=None,
                        participant_samples=None,
                        completed_at=datetime.now(UTC),
                        error_code=error_code,
                        error_message=error_message,
                    )
                )
                await db.commit()
        except Exception as persist_error:
            logger.error(
                "matchmaking_failure_state_persist_failed",
                error_code=error_code,
                error_type=type(persist_error).__name__,
            )

    @staticmethod
    def _safe_failure_details(error: Exception) -> tuple[MatchmakingErrorCode, str]:
        """Map internal failures to stable, non-technical client messages."""
        if isinstance(error, (AuthenticationError, ForbiddenError)):
            return (
                "RIOT_API_KEY_INVALID",
                "The Riot API key is invalid or expired. Please update it and try "
                "again.",
            )
        if isinstance(error, RiotAPIError):
            return (
                "riot_service_error",
                "Riot data could not be loaded for this analysis. Please try again.",
            )
        if isinstance(error, MatchmakingAnalysisRuntimeError):
            return error.code, error.client_message
        return (
            "analysis_failed",
            "The analysis did not finish. Please try again.",
        )

    async def _run_analysis(self, puuid: str, created_at: datetime) -> None:
        """Core analysis logic.

        Each spine match anchors the winrate lookups for all 10 of its
        participants to that match's own timestamp; the verdict is the average
        of the 10 per-match team and enemy averages.
        """
        logger.info("Starting matchmaking analysis")
        self._reset_run_state(puuid, created_at)
        await self._load_run_params(puuid, created_at)
        await self._load_run_routing(puuid)
        await self._mark_analysis_in_progress(puuid, created_at)

        try:
            spine_match_ids = await self._load_spine_match_ids(puuid, created_at)
            if spine_match_ids is None:
                return
            if not await self._ensure_spine_matches_ready(
                puuid, created_at, spine_match_ids
            ):
                return
            await self._initialize_progress_keys(puuid, created_at, spine_match_ids)
            spine_stats = await self._collect_match_averages(
                puuid, created_at, spine_match_ids
            )
            self._refuse_a_mostly_degraded_run()
            await self._finalize_completed_analysis(
                puuid, created_at, spine_stats, spine_size=len(spine_match_ids)
            )
        except Exception as e:
            logger.error("Analysis failed", error_type=type(e).__name__, exc_info=True)
            raise

    def _reset_run_state(self, puuid: str, created_at: datetime) -> None:
        self.requests_saved = 0
        self.api_calls_made = 0
        self.matches_analyzed = 0
        self.optional_fetch_failures = 0
        self._degraded_players = set()
        self._current_analysis_puuid = puuid
        self._current_analysis_created_at = created_at
        self._winrate_cache = {}
        self._winrate_sample_ids = {}
        self._performance_cache = {}
        self._rank_values = {}
        self._rank_tiers = {}
        self._rank_bases = {}
        self._ally_rank_puuids = set()
        self._enemy_rank_puuids = set()
        self._rank_period_accurate = 0
        self._rank_current_day = 0

    async def _load_run_params(self, puuid: str, created_at: datetime) -> None:
        """Read the run's persisted params; a resumed worker has no request."""
        analysis = await self._get_analysis(puuid, created_at)
        params = MatchmakingAnalysisParams.model_validate(analysis.params or {})
        self.match_count = params.match_count
        self.end_date = params.end_date

    async def _load_run_routing(self, puuid: str) -> None:
        """Route the run by the analysed player's platform.

        MATCH-V5 is region-scoped and LEAGUE-V4 platform-scoped, and neither
        fails on the wrong route, so no call may fall back to a default.
        """
        result = await self.db.execute(
            select(Player.platform).where(Player.puuid == puuid)
        )
        self._region = get_region_by_platform(result.scalar_one())

    @property
    def _match_region(self) -> Region:
        """The run's MATCH-V5 route; an unrouted call is a bug, not a default."""
        if self._region is None:
            raise RuntimeError("matchmaking analysis routing was not loaded")
        return self._region

    def _refuse_a_mostly_degraded_run(self, *, of_players: int | None = None) -> None:
        """Fail the run when Riot failures left too many participants unread.

        `of_players` is the most the run can still sample; passed mid-run, it
        stops an outage early instead of grinding through the rest of the spine.
        Raised, so the background wrapper stores a retryable `riot_service_error`.
        """
        sampled = of_players or len(self._ally_rank_puuids | self._enemy_rank_puuids)
        degraded = len(self._degraded_players)
        if sampled and degraded / sampled > MAX_DEGRADED_PLAYER_SHARE:
            logger.warning(
                "matchmaking_run_refused_as_degraded",
                degraded_players=degraded,
                measured_against=sampled,
                mid_run=of_players is not None,
            )
            raise MatchmakingAnalysisRuntimeError(
                "riot_service_error",
                "Riot data could not be loaded for too many players in this "
                "analysis. Please try again later.",
            )

    @property
    def _spine_end_time_seconds(self) -> int | None:
        """match-v5 `endTime` for the chosen day: exclusive next midnight UTC."""
        if self.end_date is None:
            return None
        next_midnight = datetime.combine(
            self.end_date + timedelta(days=1), time.min, tzinfo=UTC
        )
        return int(next_midnight.timestamp())

    @property
    def _rank_reference_time(self) -> datetime:
        """The moment participant ranks should describe."""
        if self.end_date is None:
            return datetime.now(UTC)
        return datetime.combine(self.end_date, time.max, tzinfo=UTC)

    @override
    async def _write_active_run(
        self, puuid: str, created_at: datetime, **values: Any
    ) -> None:
        """Guarded UPDATE of one active run, committed.

        Deliberately not used by `cancel_analysis`, which omits the maintenance
        check on purpose, nor by `_finalize_completed_analysis`, which reads the
        status back before it commits.
        """
        await ensure_riot_writer_maintenance_is_inactive(self.db)
        await guarded_run_update(
            self.db,
            MatchmakingAnalysis,
            ACTIVE_ANALYSIS_STATUSES,
            self.user_id,
            puuid,
            created_at,
            **values,
        )

    async def _mark_analysis_in_progress(
        self, puuid: str, created_at: datetime
    ) -> None:
        await self._write_active_run(
            puuid,
            created_at,
            status="in_progress",
            started_at=func.coalesce(
                MatchmakingAnalysis.started_at,
                datetime.now(UTC),
            ),
            error_code=None,
            error_message=None,
            # A worker interrupted while waiting left its reset time behind,
            # and this worker is not waiting: no stale time survives (LGA-129).
            rate_limit_reset_at=None,
        )

    async def _load_spine_match_ids(
        self, puuid: str, created_at: datetime
    ) -> list[str] | None:
        # This call cannot be skipped. Without an end date it has no endTime —
        # the actual latest matches; with one, endTime bounds the spine to the
        # matches played on or before that day.
        spine_match_ids = await self._api_fetch_match_ids(
            puuid,
            count=self.match_count,
            end_time=self._spine_end_time_seconds,
            required=True,
        )
        found = len(spine_match_ids) if spine_match_ids else 0
        if found < MIN_MATCHES_FLOOR:
            await self._complete_with_error(
                puuid,
                created_at,
                "Player doesn't have enough ranked matches for this analysis. "
                f"Found {found}, "
                f"need at least {MIN_MATCHES_FLOOR}.",
                error_code="not_enough_matches",
            )
            return None
        return spine_match_ids

    async def _ensure_spine_matches_ready(
        self, puuid: str, created_at: datetime, spine_match_ids: list[str]
    ) -> bool:
        # One batch read answers "already fully analyzed" for the whole
        # spine; only the misses cost a rate-limited API fetch.
        already_analyzed = await fully_analyzed_match_ids(self.db, spine_match_ids)
        spine_in_db_count = len(already_analyzed)
        for mid in spine_match_ids:
            if mid in already_analyzed:
                continue
            dto = await self._api_fetch_match(mid)
            if dto:
                await self._store_fetched_match(dto)

        first_participants = await self._get_match_participants(spine_match_ids[0])
        if not any(p == puuid for p, _ in first_participants):
            await self._complete_with_error(
                puuid,
                created_at,
                "The selected player could not be verified in the latest matches.",
                error_code="player_not_in_match",
            )
            return False

        logger.info(
            "Spine matches ready",
            count=len(spine_match_ids),
            in_db=spine_in_db_count,
        )
        return True

    async def _initialize_progress_keys(
        self, puuid: str, created_at: datetime, spine_match_ids: list[str]
    ) -> None:
        all_keys: list[str] = []
        anchor_match_ids: dict[str, str] = {}
        for mid in spine_match_ids:
            participants = await self._get_match_participants(mid)
            for p_puuid, _ in participants:
                all_keys.append(f"{p_puuid}:{mid}")
                anchor_match_ids.setdefault(p_puuid, mid)

        existing_analysis = await self._get_analysis(puuid, created_at)
        existing_progress = existing_analysis.puuid_progress or {}
        restored = self._restore_participant_samples(
            existing_analysis.participant_samples or {},
            anchor_match_ids,
        )
        initial_progress = {
            key: bool(existing_progress.get(key, False))
            or key.partition(":")[0] in restored
            for key in all_keys
        }
        await self._update_progress(puuid, created_at, initial_progress)
        logger.info(
            "Progress initialized",
            total_keys=len(all_keys),
            restored_participants=len(restored),
        )

    def _restore_participant_samples(
        self,
        samples: dict[str, ParticipantSampleJSON],
        anchor_match_ids: dict[str, str],
    ) -> set[str]:
        """Load the samples an interrupted worker finished into this run's caches.

        Each restored participant is a cache hit for the rest of the run, so it
        costs no Riot call. Returns who was restored.
        """
        # A sample that counts its own anchor, the player's first spine match,
        # predates LGA-140: read again, so one run never mixes both rules.
        restored = {
            p_puuid
            for p_puuid, sample in samples.items()
            if p_puuid in anchor_match_ids
            and anchor_match_ids[p_puuid] not in sample["sample_match_ids"]
        }
        for p_puuid in restored:
            sample = samples[p_puuid]
            self._winrate_cache[p_puuid] = sample["winrate"]
            if sample["sample_match_ids"]:
                self._winrate_sample_ids[p_puuid] = list(sample["sample_match_ids"])
                self.matches_analyzed += len(sample["sample_match_ids"])
            self._rank_values[p_puuid] = sample["rank_value"]
            self._rank_tiers[p_puuid] = sample["rank_tier"]
            self._count_rank_basis(p_puuid, sample["rank_basis"])
            if sample["degraded"]:
                self._degraded_players.add(p_puuid)
        return restored

    async def _collect_match_averages(
        self, puuid: str, created_at: datetime, spine_match_ids: list[str]
    ) -> list[SpineMatchStats]:
        spine_stats: list[SpineMatchStats] = []

        for idx, match_id in enumerate(spine_match_ids):
            match_anchor = await self._get_game_start_timestamp(match_id)
            if match_anchor is None:
                logger.warning(
                    "matchmaking_anchor_timestamp_missing", match_id=match_id
                )
                continue

            match_anchor_seconds = match_anchor // 1000 + 1
            logger.info(
                "matchmaking_processing_match",
                match_index=idx + 1,
                match_total=len(spine_match_ids),
                match_id=match_id,
                anchor=match_anchor,
            )
            result = await self._sample_spine_match(
                puuid,
                created_at,
                SpineAnchor(match_id, match_anchor_seconds),
                await self._get_match_platform(match_id),
            )
            if result:
                spine_stats.append(result)
            self._refuse_a_mostly_degraded_run(of_players=9 * len(spine_match_ids) + 1)

        return spine_stats

    async def _finalize_completed_analysis(
        self,
        puuid: str,
        created_at: datetime,
        spine_stats: list[SpineMatchStats],
        *,
        spine_size: int,
    ) -> None:
        # The ally rank aggregates exclude the players matchmaking never
        # chose: the analyzed player and the inferred duo partners. Both stay
        # in `player_ranks` for the client's lobby-gap line.
        excluded_allies = duo_partner_puuids(
            [(s.match_id, s.ally_puuids) for s in spine_stats],
            analyzed_puuid=puuid,
        ) | {puuid}
        results = build_completion_results(
            spine_stats,
            matches_analyzed=self.matches_analyzed,
            matches_requested=self.match_count,
            rank_summary=summarize_ranks(
                self._ally_rank_puuids - excluded_allies,
                self._enemy_rank_puuids,
                self._rank_tiers,
                self._rank_values,
            ),
            player_ranks=player_rank_map(
                self._ally_rank_puuids | self._enemy_rank_puuids,
                self._rank_tiers,
                self._rank_values,
            ),
            rank_period_accurate=self._rank_period_accurate,
            rank_current_day=self._rank_current_day,
            degraded_players=len(self._degraded_players),
            analyzed_puuid=puuid,
        )
        self.requests_saved = max(
            theoretical_max_requests(spine_size) - self.api_calls_made, 0
        )
        now = datetime.now(UTC)
        await ensure_riot_writer_maintenance_is_inactive(self.db)
        await self.db.execute(
            update(MatchmakingAnalysis)
            .where(self._active_run_where(puuid, created_at))
            .values(
                status="completed",
                results=results,
                completed_at=now,
                error_code=None,
                error_message=None,
                requests_saved=self.requests_saved,
                rate_limit_reset_at=None,
                participant_samples=None,
            )
        )

        completion_status = await self.db.execute(
            select(MatchmakingAnalysis.status).where(
                self._one_run_where(puuid, created_at)
            )
        )
        if completion_status.scalar_one_or_none() != "completed":
            await rollback_quietly(self.db)
            logger.info("Analysis completion ignored after terminal state")
            return

        await self.db.execute(
            update(Player)
            .where(Player.puuid == puuid)
            .values(last_matchmaking_analysis=now)
        )
        await self.db.commit()

        logger.info(
            "Analysis completed",
            results=results,
            requests_saved=self.requests_saved,
        )

    # ================================================================
    # Match Processing
    # ================================================================

    async def _sample_spine_match(
        self,
        analysis_puuid: str,
        analysis_created_at: datetime,
        anchor: SpineAnchor,
        platform: Platform,
    ) -> SpineMatchStats | None:
        """Process a single spine match: winrates and ranks for all participants.

        `platform` is the match's own: its ten players are ranked there, even
        when the analysed player has since moved to another server.
        """
        match_id = anchor.match_id
        participants = await self._get_match_participants(match_id)
        if not participants:
            return None

        target_team = _team_id_for_player(participants, analysis_puuid)
        if target_team is None:
            logger.warning("Current player not in match", match_id=match_id)
            return None

        team, enemy = SideSamples({}, {}), SideSamples({}, {})
        ally_puuids: list[str] = []
        enemy_puuids: list[str] = []

        for p_puuid, team_id in participants:
            # Everyone is sampled keyed by puuid; the analyzed player and the
            # duo partners are excluded later, at completion-time aggregation,
            # once the whole spine is known.
            side = team if team_id == target_team else enemy
            await self._sample_participant(
                side,
                p_puuid,
                anchor,
                platform,
                analysis_puuid,
                analysis_created_at,
            )
            if team_id == target_team:
                self._ally_rank_puuids.add(p_puuid)
                ally_puuids.append(p_puuid)
            else:
                self._enemy_rank_puuids.add(p_puuid)
                enemy_puuids.append(p_puuid)

        return SpineMatchStats(
            match_id=match_id,
            ally_puuids=ally_puuids,
            enemy_puuids=enemy_puuids,
            # DB-only by now: the participants query above stored the match.
            win=await self._get_win_status(match_id, analysis_puuid),
            ally_winrates=team.winrates,
            enemy_winrates=enemy.winrates,
            ally_performances=team.performances,
            enemy_performances=enemy.performances,
        )

    async def _sample_participant(
        self,
        side: SideSamples,
        p_puuid: str,
        anchor: SpineAnchor,
        platform: Platform,
        analysis_puuid: str,
        analysis_created_at: datetime,
    ) -> None:
        """One participant's winrate, trailing form and rank, onto their side."""
        already_sampled = p_puuid in self._winrate_cache
        failures_before = self.optional_fetch_failures
        wr = await self._cached_player_winrate(p_puuid, anchor)
        if wr is not None:
            side.winrates[p_puuid] = wr
        # After the winrate above, so the sampled match IDs it recorded exist.
        perf = await self._cached_player_performance(p_puuid)
        if perf is not None:
            side.performances[p_puuid] = perf
        await self._cached_player_rank(p_puuid, platform)
        # Every read above is cached per player, so only the first encounter
        # can fail and the set keeps the player for their later matches.
        if self.optional_fetch_failures > failures_before:
            self._degraded_players.add(p_puuid)
        if not already_sampled:
            await self._record_participant_sample(
                analysis_puuid, analysis_created_at, p_puuid
            )

    async def _cached_player_winrate(
        self, p_puuid: str, anchor: SpineAnchor
    ) -> float | None:
        if p_puuid in self._winrate_cache:
            return self._winrate_cache[p_puuid]
        failures_before = self.optional_fetch_failures
        wr = await self._calculate_player_winrate(p_puuid, anchor)
        if self.optional_fetch_failures > failures_before:
            wr = self._winrate_unless_sample_is_thin(p_puuid, wr)
        self._winrate_cache[p_puuid] = wr
        return wr

    def _winrate_unless_sample_is_thin(
        self, p_puuid: str, winrate: float | None
    ) -> float | None:
        """Drop a win rate a failed Riot read left resting on too few matches.

        The sample is forgotten with it, so Recent Form cannot describe games
        the win rate beside it no longer counts.
        """
        sample = self._winrate_sample_ids.get(p_puuid, [])
        if len(sample) >= MIN_WINRATE_SAMPLE_AFTER_FAILED_FETCH:
            return winrate
        self.matches_analyzed -= len(sample)
        self._winrate_sample_ids.pop(p_puuid, None)
        return None

    async def _cached_player_performance(
        self, p_puuid: str
    ) -> PlayerPerformance | None:
        """One player's trailing form, from exactly the matches their winrate
        counted (`_winrate_sample_ids`) -- every sampled match had a readable
        participant row when that pass finished, so this read is DB-only and
        cannot describe a different window than the figure beside it.
        """
        if p_puuid in self._performance_cache:
            return self._performance_cache[p_puuid]

        sample_ids = self._winrate_sample_ids.get(p_puuid)
        if not sample_ids:
            self._performance_cache[p_puuid] = None
            return None
        result = await self.db.execute(
            select(
                MatchParticipant.kda,
                MatchParticipant.kill_participation,
                MatchParticipant.team_damage_percentage,
            ).where(
                MatchParticipant.puuid == p_puuid,
                MatchParticipant.match_id.in_(sample_ids),
            )
        )
        perf = player_performance_from_rows(result.tuples().all())
        self._performance_cache[p_puuid] = perf
        return perf

    async def _record_participant_sample(
        self,
        analysis_puuid: str,
        analysis_created_at: datetime,
        p_puuid: str,
    ) -> None:
        """Mark one participant done and persist their sample, in one UPDATE.

        A key marked done therefore always has the sample a resumed worker
        restores instead of reading the participant from Riot again.
        """
        analysis = await self._get_analysis(analysis_puuid, analysis_created_at)
        progress = analysis.puuid_progress or {}
        for key in list(progress.keys()):
            if key.startswith(f"{p_puuid}:"):
                progress[key] = True
        # Appended in SQL, so each write carries one sample, not all of them.
        samples = func.coalesce(
            MatchmakingAnalysis.participant_samples, literal({}, JSONB)
        ).op("||", return_type=JSONB)(
            literal({p_puuid: self._participant_sample(p_puuid)}, JSONB)
        )
        await self._write_active_run(
            analysis_puuid,
            analysis_created_at,
            puuid_progress=progress,
            participant_samples=samples,
        )

    def _participant_sample(self, p_puuid: str) -> ParticipantSampleJSON:
        return {
            "winrate": self._winrate_cache.get(p_puuid),
            "sample_match_ids": list(self._winrate_sample_ids.get(p_puuid, [])),
            "rank_value": self._rank_values.get(p_puuid),
            "rank_tier": self._rank_tiers.get(p_puuid, UNRANKED),
            "rank_basis": self._rank_bases.get(p_puuid),
            "degraded": p_puuid in self._degraded_players,
        }

    # ================================================================
    # Participant Ranks
    # ================================================================

    async def _cached_player_rank(self, p_puuid: str, platform: Platform) -> None:
        """Resolve one participant's Solo/Duo rank once per run.

        Snapshot-first: a `player_leagues` row near the run's reference time is
        reused without an API call, and live fetches leave snapshots behind. A
        failed or empty read degrades to UNRANKED (auth errors still re-raise).
        """
        if p_puuid in self._rank_values:
            return

        snapshot = await self._find_rank_snapshot(p_puuid)
        if snapshot is not None:
            self._record_rank(
                p_puuid,
                snapshot.tier,
                snapshot.rank,
                snapshot.league_points,
                period_accurate=True,
            )
            return

        entries = await self._api_call_with_retries(
            lambda: self._riot.get_league_entries_by_puuid(p_puuid, platform=platform),
            required=False,
            operation="league entry fetch",
            target_puuid=p_puuid,
        )
        solo_entry = solo_duo_league_entry(entries) if entries is not None else None
        if solo_entry is None:
            self._rank_values[p_puuid] = None
            self._rank_tiers[p_puuid] = UNRANKED
            return

        self._record_rank(
            p_puuid,
            solo_entry.tier,
            solo_entry.rank,
            solo_entry.league_points,
            period_accurate=self._live_read_is_period_accurate(),
        )
        await self._store_rank_snapshot(p_puuid, solo_entry)

    def _live_read_is_period_accurate(self) -> bool:
        """Judge a live read the way `_find_rank_snapshot` judges its stored
        snapshot, so an identical rerun reports the same freshness caption
        instead of flipping current-day counts to period-accurate ones."""
        if self.end_date is None:
            return True
        now = datetime.now(UTC)
        return abs(now - self._rank_reference_time) <= HISTORICAL_RANK_WINDOW

    def _record_rank(
        self,
        p_puuid: str,
        tier: str | Tier,
        rank: str | Division | None,
        league_points: int,
        *,
        period_accurate: bool,
    ) -> None:
        tier_value = tier.value if isinstance(tier, Tier) else tier
        rank_value_arg = rank.value if isinstance(rank, Division) else rank
        self._rank_values[p_puuid] = rank_value(
            tier_value, rank_value_arg, league_points
        )
        self._rank_tiers[p_puuid] = tier_value
        self._count_rank_basis(
            p_puuid, "period_accurate" if period_accurate else "current_day"
        )

    def _count_rank_basis(self, p_puuid: str, basis: RankBasis | None) -> None:
        if basis is None:
            return
        self._rank_bases[p_puuid] = basis
        if basis == "period_accurate":
            self._rank_period_accurate += 1
        else:
            self._rank_current_day += 1

    async def _find_rank_snapshot(self, p_puuid: str) -> PlayerLeague | None:
        """The stored snapshot nearest the run's reference time, if fresh enough."""
        reference = self._rank_reference_time
        if self.end_date is None:
            window_start, window_end = reference - RANK_SNAPSHOT_MAX_AGE, reference
        else:
            window_start = reference - HISTORICAL_RANK_WINDOW
            window_end = reference + HISTORICAL_RANK_WINDOW
        distance = func.abs(
            func.extract("epoch", PlayerLeague.created_at) - reference.timestamp()
        )
        result = await self.db.execute(
            select(PlayerLeague)
            .where(
                PlayerLeague.puuid == p_puuid,
                PlayerLeague.queue_type == RANKED_SOLO_QUEUE_TYPE,
                PlayerLeague.created_at >= window_start,
                PlayerLeague.created_at <= window_end,
            )
            .order_by(distance)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _store_rank_snapshot(
        self, p_puuid: str, solo_entry: LeagueEntryDTO
    ) -> None:
        """Persist a live league read as a snapshot for future runs.

        Tracked players are skipped: Match Fetcher owns their snapshot cadence,
        and an analysis-time snapshot inside its before/after observation
        window would downgrade LP attribution to `counter_mismatch`.
        """
        tracked = await self.db.execute(
            select(Player.is_tracked_by_anyone).where(Player.puuid == p_puuid)
        )
        if tracked.scalar_one_or_none():
            return

        latest = await self.db.execute(
            select(PlayerLeague)
            .where(
                PlayerLeague.puuid == p_puuid,
                PlayerLeague.queue_type == RANKED_SOLO_QUEUE_TYPE,
            )
            .order_by(PlayerLeague.created_at.desc())
            .limit(1)
        )
        current = latest.scalar_one_or_none()
        if current is not None and league_snapshot_matches(current, solo_entry):
            return

        await ensure_riot_writer_maintenance_is_inactive(self.db)
        # INSERT-from-SELECT so the tracked check re-evaluates inside the
        # insert itself: the check above can go stale if someone starts
        # tracking this player between it and the commit.
        await self.db.execute(_untracked_snapshot_insert(p_puuid, solo_entry))
        await self.db.commit()

    async def _calculate_player_winrate(
        self,
        puuid: str,
        anchor: SpineAnchor,
    ) -> float | None:
        """A player's winrate over their last 10 ranked matches at the anchor.

        DB-first, else the API. Both reads ask for one match more than the
        sample and drop the anchoring spine match, wherever it sorts.
        """
        anchor_ms = anchor.end_time_seconds * 1000

        result = await self.db.execute(
            select(MatchParticipant.match_id, MatchParticipant.win)
            .join(Match, MatchParticipant.match_id == Match.match_id)
            .where(
                MatchParticipant.puuid == puuid,
                Match.queue_id == RANKED_SOLO_QUEUE_ID,
                Match.game_start_timestamp <= anchor_ms,
                Match.fully_analyzed.is_(True),
            )
            .order_by(Match.game_start_timestamp.desc())
            .limit(MATCHES_FOR_WINRATE + 1)
        )
        db_rows = [row for row in result.tuples().all() if row[0] != anchor.match_id][
            :MATCHES_FOR_WINRATE
        ]

        if len(db_rows) >= MATCHES_FOR_WINRATE:
            return self._winrate_from_rows(puuid, db_rows)

        match_ids = await self._get_match_ids_for_player(puuid, anchor)
        if not match_ids:
            return self._winrate_from_rows(puuid, db_rows)
        return await self._winrate_from_match_ids(match_ids, puuid)

    def _winrate_from_rows(
        self, puuid: str, rows: Sequence[tuple[str, bool]]
    ) -> float | None:
        if not rows:
            return None
        self.matches_analyzed += len(rows)
        self._winrate_sample_ids[puuid] = [match_id for match_id, _ in rows]
        return sum(win for _, win in rows) / len(rows)

    async def _winrate_from_match_ids(
        self, match_ids: list[str], puuid: str
    ) -> float | None:
        wins = 0
        sampled: list[str] = []
        for mid in match_ids:
            win = await self._get_win_status(mid, puuid)
            if win is not None:
                sampled.append(mid)
                if win:
                    wins += 1
        if not sampled:
            return None
        self.matches_analyzed += len(sampled)
        self._winrate_sample_ids[puuid] = sampled
        return wins / len(sampled)

    # ================================================================
    # Data Access (DB-first)
    # ================================================================

    async def _get_match_participants(self, match_id: str) -> list[tuple[str, int]]:
        """Get (puuid, team_id) for all participants. DB-first."""
        result = await self.db.execute(
            select(MatchParticipant.puuid, MatchParticipant.team_id).where(
                MatchParticipant.match_id == match_id
            )
        )
        rows = result.all()
        if rows:
            return [(r.puuid, r.team_id) for r in rows]

        # Not in DB → fetch from API
        dto = await self._api_fetch_match(match_id, required=True)
        if dto is None:
            return []
        await self._store_fetched_match(dto)
        return [(p.puuid, p.team_id) for p in dto.info.participants]

    async def _get_win_status(self, match_id: str, puuid: str) -> bool | None:
        """Get win status for a player in a match. DB-first."""
        result = await self.db.execute(
            select(MatchParticipant.win).where(
                MatchParticipant.match_id == match_id,
                MatchParticipant.puuid == puuid,
            )
        )
        win = result.scalar_one_or_none()
        if win is not None:
            # Found in DB - no API call needed
            return win

        # Fetch from API
        dto = await self._api_fetch_match(match_id)
        if dto is None:
            return None
        await self._store_fetched_match(dto)

        result = await self.db.execute(
            select(MatchParticipant.win).where(
                MatchParticipant.match_id == match_id,
                MatchParticipant.puuid == puuid,
            )
        )
        return result.scalar_one_or_none()

    async def _store_fetched_match(self, match_dto: MatchDTO) -> None:
        """Persist an API-fetched match only while cleanup is inactive."""
        await ensure_riot_writer_maintenance_is_inactive(self.db)
        await upsert_match(self.db, match_dto)

    async def _get_game_start_timestamp(self, match_id: str) -> int | None:
        """Get game_start_timestamp for a match from DB."""
        result = await self.db.execute(
            select(Match.game_start_timestamp).where(Match.match_id == match_id)
        )
        return result.scalar_one_or_none()

    async def _get_match_platform(self, match_id: str) -> Platform:
        """The platform a stored spine match was played on."""
        result = await self.db.execute(
            select(Match.platform).where(Match.match_id == match_id)
        )
        return Platform(normalize_platform(result.scalar_one()))

    async def _get_match_ids_for_player(
        self,
        puuid: str,
        anchor: SpineAnchor,
    ) -> list[str]:
        """A player's last ranked match IDs at the anchor, from the API,
        without the spine match (one more is asked for to make up for it)."""
        match_ids = await self._api_fetch_match_ids(
            puuid,
            count=MATCHES_FOR_WINRATE + 1,
            end_time=anchor.end_time_seconds,
        )
        return [mid for mid in match_ids if mid != anchor.match_id][
            :MATCHES_FOR_WINRATE
        ]

    # ================================================================
    # Rate-Limited API Calls
    # ================================================================

    @property
    def _riot(self) -> RiotAPIClient:
        """The Riot client, which only the background instance carries."""
        if self.riot_client is None:
            raise AuthenticationError(
                "Riot API calls are not available on the request-scoped service"
            )
        return self.riot_client

    async def _api_fetch_match_ids(
        self,
        puuid: str,
        count: int = 10,
        end_time: int | None = None,
        *,
        required: bool = False,
    ) -> list[str]:
        """Fetch match IDs from Riot API with rate limit handling."""
        match_list = await self._api_call_with_retries(
            lambda: self._riot.get_match_list_by_puuid(
                puuid=puuid,
                start=0,
                count=count,
                queue=RANKED_SOLO_QUEUE_ID,
                end_time=end_time,
                region=self._match_region,
            ),
            required=required,
            operation="match ID fetch",
            # Not the analysis subject bound in contextvars — this is whichever
            # participant's history is being fetched right now.
            target_puuid=puuid,
        )
        return match_list.match_ids if match_list else []

    async def _api_fetch_match(
        self, match_id: str, *, required: bool = False
    ) -> MatchDTO | None:
        """Fetch a single match from API. Returns MatchDTO or None."""
        return await self._api_call_with_retries(
            lambda: self._riot.get_match(match_id, region=self._match_region),
            required=required,
            operation="match fetch",
            match_id=match_id,
        )

    # ================================================================
    # Analysis Record Helpers
    # ================================================================

    async def _get_analysis(
        self, puuid: str, created_at: datetime
    ) -> MatchmakingAnalysis:
        result = await self.db.execute(
            select(MatchmakingAnalysis).where(self._active_run_where(puuid, created_at))
        )
        return result.scalar_one()

    async def _update_progress(
        self, puuid: str, created_at: datetime, progress: dict[str, bool]
    ) -> None:
        await self._write_active_run(puuid, created_at, puuid_progress=progress)

    async def _complete_with_error(
        self,
        puuid: str,
        created_at: datetime,
        msg: str,
        *,
        error_code: str,
    ) -> None:
        logger.warning("Analysis ended without results", code=error_code)
        await self._write_active_run(
            puuid,
            created_at,
            status="failed",
            completed_at=datetime.now(UTC),
            results=None,
            error_code=error_code,
            error_message=msg,
            rate_limit_reset_at=None,
            participant_samples=None,
        )
