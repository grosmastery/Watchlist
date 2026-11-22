from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from watchlist.catalog.models import Episode, Season
from watchlist.tracking.models import WatchedEpisode


@dataclass(frozen=True, slots=True)
class SeriesDuration:
    total: int
    remaining: int
    estimated: bool


def estimate(count: int, known: int, known_minutes: int, average: float) -> int:
    return round(known_minutes + (count - known) * average)


async def series_duration(
    session: AsyncSession, user_id: int, title_id: int, today: date
) -> SeriesDuration | None:
    aired = Episode.air_date <= today
    unwatched = and_(aired, WatchedEpisode.episode_id.is_(None))
    row = (
        await session.execute(
            select(
                func.count().filter(aired),
                func.count(Episode.runtime).filter(aired),
                func.coalesce(func.sum(Episode.runtime).filter(aired), 0),
                func.count().filter(unwatched),
                func.count(Episode.runtime).filter(unwatched),
                func.coalesce(func.sum(Episode.runtime).filter(unwatched), 0),
            )
            .select_from(Episode)
            .join(Season, Season.id == Episode.season_id)
            .outerjoin(
                WatchedEpisode,
                and_(WatchedEpisode.episode_id == Episode.id, WatchedEpisode.user_id == user_id),
            )
            .where(Season.title_id == title_id, Season.number > 0)
        )
    ).one()
    count, known, known_minutes, left, left_known, left_minutes = (int(value or 0) for value in row)
    if known == 0:
        return None
    average = known_minutes / known
    return SeriesDuration(
        total=estimate(count, known, known_minutes, average),
        remaining=estimate(left, left_known, left_minutes, average),
        estimated=known < count,
    )
