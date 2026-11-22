from datetime import UTC, datetime, timedelta

import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from tests import tmdb_fakes
from tests.conftest import create_title, create_user
from tests.factories import AIRED, FAR_FUTURE, TODAY, create_series
from tests.test_progress_routes import headers, login
from watchlist.catalog.models import Episode, Season, Title, TitleType
from watchlist.catalog.service import import_title
from watchlist.integrations.tmdb import TMDBClient
from watchlist.tasks.sync import backfill_movie_runtimes
from watchlist.templating import format_duration
from watchlist.tracking.duration import SeriesDuration, series_duration
from watchlist.tracking.models import WatchedEpisode

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)


async def set_runtimes(
    session: AsyncSession, episode_ids: list[int], runtimes: list[int | None]
) -> None:
    for episode_id, runtime in zip(episode_ids, runtimes, strict=True):
        await session.execute(
            update(Episode).where(Episode.id == episode_id).values(runtime=runtime)
        )


async def watch(session: AsyncSession, user_id: int, *episode_ids: int) -> None:
    session.add_all(WatchedEpisode(user_id=user_id, episode_id=item) for item in episode_ids)
    await session.flush()


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (45, "45 хв"),
        (60, "1 год"),
        (148, "2 год 28 хв"),
        (599, "9 год 59 хв"),
        (600, "10 год"),
        (3725, "62 год"),
    ],
)
def test_format_duration(minutes: int, expected: str) -> None:
    assert format_duration(minutes) == expected


async def test_duration_sums_aired_episodes_and_remaining(db_session: AsyncSession) -> None:
    user_id = await create_user(db_session)
    series = await create_series(db_session, [[AIRED, AIRED], [AIRED, FAR_FUTURE]])
    await set_runtimes(db_session, series.episode_ids[0], [50, 60])
    await set_runtimes(db_session, series.episode_ids[1], [70, 80])
    await watch(db_session, user_id, series.episode(1, 1))

    duration = await series_duration(db_session, user_id, series.title_id, TODAY)

    assert duration == SeriesDuration(total=180, remaining=130, estimated=False)


async def test_duration_estimates_missing_runtimes(db_session: AsyncSession) -> None:
    user_id = await create_user(db_session)
    series = await create_series(db_session, [[AIRED, AIRED, AIRED]])
    await set_runtimes(db_session, series.episode_ids[0], [40, 60, None])
    await watch(db_session, user_id, series.episode(1, 1))

    duration = await series_duration(db_session, user_id, series.title_id, TODAY)

    assert duration == SeriesDuration(total=150, remaining=110, estimated=True)


async def test_duration_ignores_specials(db_session: AsyncSession) -> None:
    user_id = await create_user(db_session)
    series = await create_series(db_session, [[AIRED]])
    await set_runtimes(db_session, series.episode_ids[0], [30])
    special = Season(title_id=series.title_id, number=0, name="Спецвипуски")
    db_session.add(special)
    await db_session.flush()
    db_session.add(
        Episode(season_id=special.id, number=1, name="Бонус", air_date=AIRED, runtime=90)
    )
    await db_session.flush()

    duration = await series_duration(db_session, user_id, series.title_id, TODAY)

    assert duration == SeriesDuration(total=30, remaining=30, estimated=False)


async def test_duration_unknown_without_runtimes(db_session: AsyncSession) -> None:
    user_id = await create_user(db_session)
    series = await create_series(db_session, [[AIRED, AIRED]])

    assert await series_duration(db_session, user_id, series.title_id, TODAY) is None


async def test_title_page_shows_series_duration(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    series = await create_series(db_session, [[AIRED, AIRED, AIRED]])
    await set_runtimes(db_session, series.episode_ids[0], [60, 60, 60])
    await watch(db_session, user_id, series.episode(1, 1))

    response = await client.get(f"/titles/{series.title_id}")

    assert "3 год на весь серіал" in response.text
    assert 'Лишилось дивитись: <span class="font-bold text-fg">2 год</span>' in response.text


async def test_title_page_hides_remaining_before_first_episode(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    series = await create_series(db_session, [[AIRED, AIRED]])
    await set_runtimes(db_session, series.episode_ids[0], [45, None])

    response = await client.get(f"/titles/{series.title_id}")

    assert "≈ 1 год 30 хв на весь серіал" in response.text
    assert "Лишилось дивитись" not in response.text


async def test_marking_episode_updates_remaining(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    series = await create_series(db_session, [[AIRED, AIRED, AIRED]])
    await set_runtimes(db_session, series.episode_ids[0], [20, 20, 20])

    response = await client.post(
        f"/episodes/{series.episode(1, 1)}/watched?view=title", headers=await headers(client)
    )

    assert 'Лишилось дивитись: <span class="font-bold text-fg">40 хв</span>' in response.text


async def test_movie_import_stores_runtime(
    client: AsyncClient,
    db_session: AsyncSession,
    tmdb_client: TMDBClient,
    tmdb_mock: respx.MockRouter,
) -> None:
    await login(client, db_session)
    tmdb_mock.get("/movie/27205").respond(json=tmdb_fakes.movie())

    title_id = await import_title(db_session, tmdb_client, TitleType.MOVIE, 27205)
    response = await client.get(f"/titles/{title_id}")

    assert "<span>2 год 28 хв</span>" in response.text
    assert "на весь серіал" not in response.text


async def test_backfill_loads_missing_movie_runtimes(
    db_session: AsyncSession, tmdb_client: TMDBClient, tmdb_mock: respx.MockRouter
) -> None:
    stale = await create_title(db_session, "Старий", tmdb_id=27205, title_type="movie")
    fresh = await create_title(db_session, "Свіжий", tmdb_id=500, title_type="movie")
    await create_title(db_session, "Серіал", tmdb_id=600)
    await db_session.execute(
        update(Title).where(Title.id == fresh).values(last_synced_at=NOW - timedelta(days=1))
    )
    route = tmdb_mock.get("/movie/27205").respond(json=tmdb_fakes.movie())

    result = await backfill_movie_runtimes(db_session, tmdb_client, NOW)

    assert (result.candidates, result.updated, result.failed) == (1, 1, 0)
    assert route.call_count == 1
    movie = await db_session.get(Title, stale, populate_existing=True)
    assert movie is not None
    assert movie.runtime == 148
