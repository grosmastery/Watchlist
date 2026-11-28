from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from watchlist.hidden.models import HiddenTitle
from watchlist.home.feeds import Card
from watchlist.integrations.tmdb_schemas import MediaType

TitleKey = tuple[MediaType, int]


class HideRequest(BaseModel):
    media_type: Literal["tv", "movie"]
    tmdb_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=500)
    poster_path: str | None = Field(default=None, max_length=255, pattern=r"^/[\w.\-]+$")
    subtitle: str = Field(default="", max_length=100)

    @field_validator("poster_path", mode="before")
    @classmethod
    def blank_poster(cls, value: object) -> object:
        return value or None


def to_key(media_type: str, tmdb_id: int) -> TitleKey:
    return ("tv" if media_type == "tv" else "movie", tmdb_id)


async def hidden_keys(session: AsyncSession, user_id: int) -> set[TitleKey]:
    rows = await session.execute(
        select(HiddenTitle.media_type, HiddenTitle.tmdb_id).where(HiddenTitle.user_id == user_id)
    )
    return {to_key(media_type, tmdb_id) for media_type, tmdb_id in rows}


def without_hidden(cards: list[Card], hidden: set[TitleKey]) -> list[Card]:
    return [card for card in cards if card.key not in hidden]


async def is_hidden(session: AsyncSession, user_id: int, media_type: str, tmdb_id: int) -> bool:
    found = await session.get(HiddenTitle, (user_id, media_type, tmdb_id))
    return found is not None


async def hide_title(session: AsyncSession, user_id: int, request: HideRequest) -> None:
    values = request.model_dump()
    statement = insert(HiddenTitle).values(user_id=user_id, **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[HiddenTitle.user_id, HiddenTitle.media_type, HiddenTitle.tmdb_id],
            set_={**values, "hidden_at": func.now()},
        )
    )


async def unhide_title(session: AsyncSession, user_id: int, media_type: str, tmdb_id: int) -> bool:
    result = await session.execute(
        delete(HiddenTitle)
        .where(
            HiddenTitle.user_id == user_id,
            HiddenTitle.media_type == media_type,
            HiddenTitle.tmdb_id == tmdb_id,
        )
        .returning(HiddenTitle.tmdb_id)
    )
    return result.first() is not None


async def list_hidden(session: AsyncSession, user_id: int) -> list[HiddenTitle]:
    rows = await session.scalars(
        select(HiddenTitle)
        .where(HiddenTitle.user_id == user_id)
        .order_by(HiddenTitle.hidden_at.desc(), HiddenTitle.tmdb_id.desc())
    )
    return list(rows)


async def hidden_count(session: AsyncSession, user_id: int) -> int:
    count = await session.scalar(
        select(func.count()).select_from(HiddenTitle).where(HiddenTitle.user_id == user_id)
    )
    return count or 0
