import secrets
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from watchlist.catalog.models import Title
from watchlist.collections.models import (
    DESCRIPTION_MAX_LENGTH,
    NAME_MAX_LENGTH,
    Collection,
    CollectionItem,
    Visibility,
)

COVER_SIZE = 4
COLLECTIONS_LIMIT = 100
ITEMS_LIMIT = 500

Direction = Literal["up", "down"]


class CollectionNotFoundError(Exception):
    pass


class TitleNotFoundError(Exception):
    pass


class CollectionLimitError(Exception):
    pass


class InvalidCollectionError(ValueError):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__(errors)
        self.errors = errors


@dataclass(frozen=True)
class CollectionForm:
    name: str
    description: str


@dataclass(frozen=True)
class CollectionSummary:
    collection: Collection
    count: int
    covers: list[str | None]


@dataclass(frozen=True)
class PickerOption:
    collection: Collection
    contains: bool


def new_share_token() -> str:
    return secrets.token_urlsafe(16)


def clean_form(name: str, description: str) -> CollectionForm:
    name = " ".join(name.split())
    description = description.replace("\r\n", "\n").strip()
    errors: dict[str, str] = {}
    if not name:
        errors["name"] = "Вкажіть назву добірки."
    elif len(name) > NAME_MAX_LENGTH:
        errors["name"] = f"Назва може містити до {NAME_MAX_LENGTH} символів."
    if len(description) > DESCRIPTION_MAX_LENGTH:
        errors["description"] = f"Опис може містити до {DESCRIPTION_MAX_LENGTH} символів."
    if errors:
        raise InvalidCollectionError(errors)
    return CollectionForm(name, description)


async def create_collection(
    session: AsyncSession, user_id: int, name: str, description: str = ""
) -> Collection:
    form = clean_form(name, description)
    count = await session.scalar(
        select(func.count()).select_from(Collection).where(Collection.user_id == user_id)
    )
    if (count or 0) >= COLLECTIONS_LIMIT:
        raise CollectionLimitError
    collection = Collection(
        user_id=user_id,
        name=form.name,
        description=form.description,
        visibility=Visibility.PRIVATE,
        share_token=new_share_token(),
    )
    session.add(collection)
    await session.flush()
    await session.refresh(collection)
    return collection


async def get_own_collection(
    session: AsyncSession, user_id: int, collection_id: int, *, with_items: bool = False
) -> Collection:
    statement = select(Collection).where(
        Collection.id == collection_id, Collection.user_id == user_id
    )
    if with_items:
        statement = statement.options(
            selectinload(Collection.items).selectinload(CollectionItem.title)
        )
    collection = await session.scalar(statement.execution_options(populate_existing=True))
    if collection is None:
        raise CollectionNotFoundError(collection_id)
    return collection


async def get_shared_collection(session: AsyncSession, token: str) -> Collection:
    collection = await session.scalar(
        select(Collection)
        .where(Collection.share_token == token, Collection.visibility == Visibility.LINK)
        .options(
            selectinload(Collection.owner),
            selectinload(Collection.items).selectinload(CollectionItem.title),
        )
    )
    if collection is None:
        raise CollectionNotFoundError(token)
    return collection


async def update_collection(
    session: AsyncSession, user_id: int, collection_id: int, name: str, description: str
) -> Collection:
    form = clean_form(name, description)
    collection = await get_own_collection(session, user_id, collection_id)
    collection.name = form.name
    collection.description = form.description
    await session.flush()
    return collection


async def delete_collection(session: AsyncSession, user_id: int, collection_id: int) -> None:
    result = await session.execute(
        delete(Collection)
        .where(Collection.id == collection_id, Collection.user_id == user_id)
        .returning(Collection.id)
    )
    if result.first() is None:
        raise CollectionNotFoundError(collection_id)


async def set_visibility(
    session: AsyncSession, user_id: int, collection_id: int, visibility: Visibility
) -> Collection:
    collection = await get_own_collection(session, user_id, collection_id)
    collection.visibility = visibility
    await session.flush()
    return collection


async def regenerate_link(session: AsyncSession, user_id: int, collection_id: int) -> Collection:
    collection = await get_own_collection(session, user_id, collection_id)
    collection.share_token = new_share_token()
    await session.flush()
    return collection


async def touch(session: AsyncSession, collection_id: int) -> None:
    await session.execute(
        update(Collection).where(Collection.id == collection_id).values(updated_at=func.now())
    )


async def add_item(session: AsyncSession, user_id: int, collection_id: int, title_id: int) -> None:
    await get_own_collection(session, user_id, collection_id)
    if await session.get(Title, title_id) is None:
        raise TitleNotFoundError(title_id)
    count, last = (
        await session.execute(
            select(func.count(), func.max(CollectionItem.position)).where(
                CollectionItem.collection_id == collection_id
            )
        )
    ).one()
    if count >= ITEMS_LIMIT:
        raise CollectionLimitError
    await session.execute(
        insert(CollectionItem)
        .values(collection_id=collection_id, title_id=title_id, position=(last or 0) + 1)
        .on_conflict_do_nothing(
            index_elements=[CollectionItem.collection_id, CollectionItem.title_id]
        )
    )
    await touch(session, collection_id)


async def remove_item(
    session: AsyncSession, user_id: int, collection_id: int, title_id: int
) -> None:
    await get_own_collection(session, user_id, collection_id)
    await session.execute(
        delete(CollectionItem).where(
            CollectionItem.collection_id == collection_id, CollectionItem.title_id == title_id
        )
    )
    await touch(session, collection_id)


async def move_item(
    session: AsyncSession, user_id: int, collection_id: int, title_id: int, direction: Direction
) -> None:
    collection = await get_own_collection(session, user_id, collection_id, with_items=True)
    items = list(collection.items)
    index = next((i for i, item in enumerate(items) if item.title_id == title_id), None)
    if index is None:
        return
    other = index - 1 if direction == "up" else index + 1
    if not 0 <= other < len(items):
        return
    items[index], items[other] = items[other], items[index]
    for position, item in enumerate(items, start=1):
        item.position = position
    await session.flush()
    await touch(session, collection_id)


async def list_collections(session: AsyncSession, user_id: int) -> list[CollectionSummary]:
    collections = list(
        await session.scalars(
            select(Collection)
            .where(Collection.user_id == user_id)
            .order_by(Collection.updated_at.desc(), Collection.id.desc())
        )
    )
    if not collections:
        return []
    ranked = (
        select(
            CollectionItem.collection_id,
            Title.poster_path,
            func.row_number()
            .over(partition_by=CollectionItem.collection_id, order_by=CollectionItem.position)
            .label("rank"),
            func.count().over(partition_by=CollectionItem.collection_id).label("total"),
        )
        .join(Title, Title.id == CollectionItem.title_id)
        .where(CollectionItem.collection_id.in_([item.id for item in collections]))
        .subquery()
    )
    rows = await session.execute(
        select(ranked.c.collection_id, ranked.c.poster_path, ranked.c.total)
        .where(ranked.c.rank <= COVER_SIZE)
        .order_by(ranked.c.collection_id, ranked.c.rank)
    )
    covers: dict[int, list[str | None]] = {}
    totals: dict[int, int] = {}
    for collection_id, poster_path, total in rows:
        covers.setdefault(collection_id, []).append(poster_path)
        totals[collection_id] = total
    return [
        CollectionSummary(item, totals.get(item.id, 0), covers.get(item.id, []))
        for item in collections
    ]


async def picker_options(session: AsyncSession, user_id: int, title_id: int) -> list[PickerOption]:
    contains = CollectionItem.title_id.is_not(None)
    rows = await session.execute(
        select(Collection, contains)
        .outerjoin(
            CollectionItem,
            (CollectionItem.collection_id == Collection.id) & (CollectionItem.title_id == title_id),
        )
        .where(Collection.user_id == user_id)
        .order_by(func.lower(Collection.name), Collection.id)
    )
    return [PickerOption(collection, included) for collection, included in rows]
