from collections.abc import Iterable
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from watchlist.tracking.models import Rewatch, UserTitle
from watchlist.tracking.service import EntryNotFoundError, get_entry


class FutureRewatchError(ValueError):
    pass


async def list_rewatches(session: AsyncSession, entry_id: int) -> list[Rewatch]:
    rows = await session.scalars(
        select(Rewatch)
        .where(Rewatch.user_title_id == entry_id)
        .order_by(Rewatch.watched_on.desc(), Rewatch.id.desc())
    )
    return list(rows)


async def add_rewatch(
    session: AsyncSession, user_id: int, title_id: int, watched_on: date, today: date
) -> Rewatch:
    if watched_on > today:
        raise FutureRewatchError(watched_on)
    entry = await get_entry(session, user_id, title_id)
    if entry is None:
        raise EntryNotFoundError(title_id)
    rewatch = Rewatch(user_title_id=entry.id, watched_on=watched_on)
    session.add(rewatch)
    await session.flush()
    return rewatch


async def remove_rewatch(
    session: AsyncSession, user_id: int, title_id: int, rewatch_id: int
) -> bool:
    owned = select(UserTitle.id).where(UserTitle.user_id == user_id, UserTitle.title_id == title_id)
    result = await session.execute(
        delete(Rewatch)
        .where(Rewatch.id == rewatch_id, Rewatch.user_title_id.in_(owned.scalar_subquery()))
        .returning(Rewatch.id)
    )
    return result.first() is not None


async def rewatch_counts(
    session: AsyncSession, user_id: int, title_ids: Iterable[int]
) -> dict[int, int]:
    ids = list(title_ids)
    if not ids:
        return {}
    rows = await session.execute(
        select(UserTitle.title_id, func.count(Rewatch.id))
        .join(Rewatch, Rewatch.user_title_id == UserTitle.id)
        .where(UserTitle.user_id == user_id, UserTitle.title_id.in_(ids))
        .group_by(UserTitle.title_id)
    )
    counts: dict[int, int] = {}
    for title_id, count in rows:
        counts[title_id] = count
    return counts
