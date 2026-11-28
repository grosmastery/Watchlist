from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, Path, Request, status
from fastapi.responses import HTMLResponse, Response

from watchlist.auth.dependencies import DbSession, RequiredUser
from watchlist.catalog.models import Title
from watchlist.csrf import csrf_protect
from watchlist.hidden.service import (
    HideRequest,
    hidden_count,
    hide_title,
    is_hidden,
    list_hidden,
    unhide_title,
)
from watchlist.templating import render_error, templates
from watchlist.tracking.service import get_entry

router = APIRouter(tags=["hidden"])

CSRF = [Depends(csrf_protect)]
HIDDEN_CHANGED_EVENT = "hidden-changed"


def title_subtitle(title: Title) -> str:
    label = "Серіал" if title.is_series else "Фільм"
    return f"{label} · {title.release_date.year}" if title.release_date else label


def not_found(request: Request) -> HTMLResponse:
    return render_error(
        request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такого тайтлу немає в каталозі."
    )


async def hide_control(
    request: Request, session: DbSession, user_id: int, title: Title
) -> HTMLResponse:
    context = {
        "title": title,
        "hidden": await is_hidden(session, user_id, title.type.tmdb_type, title.tmdb_id),
        "listed": await get_entry(session, user_id, title.id) is not None,
    }
    return templates.TemplateResponse(request, "hidden/_control.html", context)


@router.get("/hidden", response_class=HTMLResponse)
async def hidden_page(request: Request, user: RequiredUser, session: DbSession) -> HTMLResponse:
    context = {"items": await list_hidden(session, user.id)}
    return templates.TemplateResponse(request, "hidden/index.html", context)


@router.post("/hidden", dependencies=CSRF)
async def hide_card(
    user: RequiredUser, session: DbSession, item: Annotated[HideRequest, Form()]
) -> Response:
    await hide_title(session, user.id, item)
    await session.commit()
    return Response(headers={"HX-Trigger": HIDDEN_CHANGED_EVENT})


@router.delete("/hidden/{media_type}/{tmdb_id}", dependencies=CSRF)
async def unhide_card(
    user: RequiredUser,
    session: DbSession,
    media_type: Literal["tv", "movie"],
    tmdb_id: Annotated[int, Path(gt=0)],
) -> Response:
    await unhide_title(session, user.id, media_type, tmdb_id)
    await session.commit()
    if await hidden_count(session, user.id) == 0:
        return Response(headers={"HX-Refresh": "true"})
    return Response()


@router.get("/titles/{title_id}/hide", response_class=HTMLResponse)
async def title_hide_control(
    request: Request, user: RequiredUser, session: DbSession, title_id: Annotated[int, Path(gt=0)]
) -> HTMLResponse:
    title = await session.get(Title, title_id)
    if title is None:
        return HTMLResponse("")
    return await hide_control(request, session, user.id, title)


@router.post("/titles/{title_id}/hide", dependencies=CSRF, response_model=None)
async def hide_from_title(
    request: Request, user: RequiredUser, session: DbSession, title_id: Annotated[int, Path(gt=0)]
) -> Response:
    title = await session.get(Title, title_id)
    if title is None:
        return not_found(request)
    item = HideRequest(
        media_type=title.type.tmdb_type,
        tmdb_id=title.tmdb_id,
        name=title.name[:500],
        poster_path=title.poster_path,
        subtitle=title_subtitle(title),
    )
    await hide_title(session, user.id, item)
    await session.commit()
    return await hide_control(request, session, user.id, title)


@router.delete("/titles/{title_id}/hide", dependencies=CSRF, response_model=None)
async def unhide_from_title(
    request: Request, user: RequiredUser, session: DbSession, title_id: Annotated[int, Path(gt=0)]
) -> Response:
    title = await session.get(Title, title_id)
    if title is None:
        return not_found(request)
    await unhide_title(session, user.id, title.type.tmdb_type, title.tmdb_id)
    await session.commit()
    return await hide_control(request, session, user.id, title)
