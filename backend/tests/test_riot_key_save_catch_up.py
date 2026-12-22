"""Saving a Riot key runs the jobs that could not run without one.

Every run without a key fails, so its job is owed; only a restart used to pay
that back. Each test saves a key through the route and reads what the
scheduler was given.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.features.auth.users.models import User
from app.features.jobs import scheduler as scheduler_module
from app.features.jobs.models import JobExecution, JobType
from app.features.settings.router import update_riot_api_key
from app.features.settings.schemas import SettingResponse, SettingUpdate
from app.features.settings.service import SettingsService

FETCHER_ID = 1
UPDATER_ID = 2
INTERVAL = timedelta(hours=1)
SAVED_AT = datetime(2026, 1, 1, tzinfo=UTC)


class _SchedulerDouble:
    """Holds one-shot entries by id, as APScheduler's job store does."""

    def __init__(self) -> None:
        self.entries: dict[str, dict[str, object]] = {}

    def add_job(
        self, _func: Callable[..., object], *, id: str, **entry: object
    ) -> None:
        self.entries[id] = entry


class _ActiveConfigurationsSession:
    """Answers the one query for the active job configurations."""

    async def execute(self, _statement: object) -> SimpleNamespace:
        configurations = [
            SimpleNamespace(
                id=job_id,
                name=job_type.value,
                job_type=job_type,
                schedule=str(int(INTERVAL.total_seconds())),
                config_json={},
            )
            for job_id, job_type in (
                (FETCHER_ID, JobType.MATCH_FETCHER),
                (UPDATER_ID, JobType.PLAYER_UPDATER),
            )
        ]
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: configurations)
        )


@pytest.fixture
def scheduler(monkeypatch: pytest.MonkeyPatch) -> _SchedulerDouble:
    """A started scheduler over two active hourly jobs."""

    @asynccontextmanager
    async def get_session() -> AsyncGenerator[_ActiveConfigurationsSession]:
        yield _ActiveConfigurationsSession()

    double = _SchedulerDouble()
    monkeypatch.setattr(scheduler_module.db_manager, "get_session", get_session)
    monkeypatch.setattr(scheduler_module, "_scheduler", double)
    return double


def _last_covering_runs(
    monkeypatch: pytest.MonkeyPatch, ages: dict[int, timedelta | None]
) -> None:
    """Set how long ago each job last covered every player; None is never."""

    async def last_covering_execution(job_config_id: int) -> JobExecution | None:
        age = ages[job_config_id]
        if age is None:
            return None
        return cast(JobExecution, SimpleNamespace(started_at=datetime.now(UTC) - age))

    monkeypatch.setattr(
        scheduler_module, "_last_covering_execution", last_covering_execution
    )


async def _save_key(*, refused: str | None = None) -> SettingResponse:
    """Save a key through the route, over a service that accepts or refuses it."""
    saved = SettingResponse(
        key="riot_api_key",
        masked_value="RGAPI-...zzzz",
        category="riot_api",
        is_sensitive=True,
        created_at=SAVED_AT,
        updated_at=SAVED_AT,
    )
    service = SimpleNamespace(
        update_setting=AsyncMock(
            return_value=saved, side_effect=ValueError(refused) if refused else None
        )
    )
    return await update_riot_api_key(
        SettingUpdate(value="RGAPI-" + "z" * 36),
        settings_service=cast(SettingsService, service),
        current_user=cast(User, SimpleNamespace(id=1)),
    )


async def test_saving_a_key_queues_one_run_for_each_owed_job(
    monkeypatch: pytest.MonkeyPatch, scheduler: _SchedulerDouble
) -> None:
    """A key-less start fails both jobs; the key must not wait for a restart.

    Without this the Match Fetcher waits out its interval and the Player
    Updater up to a day, with a working key stored the whole time.
    """
    _last_covering_runs(
        monkeypatch, {FETCHER_ID: None, UPDATER_ID: INTERVAL + timedelta(minutes=1)}
    )

    await _save_key()
    # A second save before the first one's entries dispatch must not double them.
    await _save_key()

    assert set(scheduler.entries) == {
        f"overdue_job_{FETCHER_ID}",
        f"overdue_job_{UPDATER_ID}",
    }
    assert {entry["trigger"] for entry in scheduler.entries.values()} == {"date"}


async def test_saving_a_key_queues_nothing_while_every_job_is_covered(
    monkeypatch: pytest.MonkeyPatch, scheduler: _SchedulerDouble
) -> None:
    """Replacing a working key owes nothing, so it may not spend Riot calls."""
    _last_covering_runs(
        monkeypatch,
        {FETCHER_ID: timedelta(minutes=5), UPDATER_ID: INTERVAL - timedelta(minutes=1)},
    )

    await _save_key()

    assert scheduler.entries == {}


async def test_a_refused_key_queues_nothing(
    monkeypatch: pytest.MonkeyPatch, scheduler: _SchedulerDouble
) -> None:
    """A run on the old key would only fail again and rewrite the job history."""
    _last_covering_runs(monkeypatch, {FETCHER_ID: None, UPDATER_ID: None})

    with pytest.raises(HTTPException) as refusal:
        await _save_key(refused="Invalid Riot API key: API key has expired")

    assert refusal.value.status_code == 400
    assert scheduler.entries == {}


@pytest.mark.usefixtures("scheduler")
async def test_saving_a_key_looks_for_no_owed_job_without_a_scheduler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler can be off while the API serves; nothing may run then.

    That is a normal state, so the save must not go looking for work it could
    only fail to queue.
    """
    last_covering_execution = AsyncMock(return_value=None)
    monkeypatch.setattr(
        scheduler_module, "_last_covering_execution", last_covering_execution
    )
    monkeypatch.setattr(scheduler_module, "_scheduler", None)

    saved = await _save_key()

    assert saved.masked_value == "RGAPI-...zzzz"
    last_covering_execution.assert_not_awaited()


async def test_a_scheduler_fault_does_not_fail_a_key_that_was_saved(
    monkeypatch: pytest.MonkeyPatch, scheduler: _SchedulerDouble
) -> None:
    """The key is committed first; an error would tell the admin it was not."""
    _last_covering_runs(monkeypatch, {FETCHER_ID: None, UPDATER_ID: None})

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("job store unavailable")

    monkeypatch.setattr(scheduler, "add_job", refuse)

    saved = await _save_key()

    assert saved.masked_value == "RGAPI-...zzzz"
