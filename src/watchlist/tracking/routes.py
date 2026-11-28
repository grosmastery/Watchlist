from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Path, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from watchlist.auth.dependencies import DbSession, RequiredUser
from watchlist.catalog.models import TitleType
from watchlist.csrf import csrf_protect
from watchlist.templating import render_error, templates
from watchlist.tracking.models import NOTE_MAX_LENGTH, ListStatus, UserTitle
from watchlist.tracking.progress import utc_today
from watchlist.tracking.rewatches import (
    FutureRewatchError,
    add_rewatch,
    list_rewatches,
    remove_rewatch,
    rewatch_counts,
)
from watchlist.tracking.seasons import season_news
from watchlist.tracking.service import (
    UNSET,
    EntryNotFoundError,
    InvalidRatingError,
    ListFilters,
    ListSort,
    NoteTooLongError,
    TitleNotFoundError,
    Unset,
    add_to_list,
    count_by_status,
    get_entry,
    list_entries,
    list_genres,
    rate_title,
    remove_from_list,
    save_note,
    update_entry,
)

router = APIRouter(tags=["tracking"])

LIST_CHANGED_EVENT = "list-changed"

View = Annotated[Literal["title", "list"], Query()]
StatusFilter = Annotated[ListStatus | None, Query(alias="status")]
TypeFilter = Annotated[Literal["", "series", "movie"], Query(alias="type")]
GenreFilter = Annotated[str | None, Query(max_length=100)]
SortOrder = Annotated[ListSort, Query()]


def list_filters(
    status_filter: StatusFilter = None,
    type_filter: TypeFilter = "",
    genre: GenreFilter = None,
    sort: SortOrder = ListSort.UPDATED,
) -> ListFilters:
    title_type = TitleType(type_filter) if type_filter else None
    return ListFilters(status_filter, title_type, genre or None, sort)


Filters = Annotated[ListFilters, Depends(list_filters)]


def filter_query(filters: ListFilters) -> str:
    params = {
        "type": filters.title_type.value if filters.title_type else None,
        "genre": filters.genre,
        "sort": filters.sort.value if filters.sort is not ListSort.UPDATED else None,
    }
    return urlencode({key: value for key, value in params.items() if value})


def filters_context(filters: ListFilters) -> dict[str, object]:
    return {
        "filters": filters,
        "current_status": filters.status,
        "filter_query": filter_query(filters),
    }


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def controls_response(
    request: Request, title_id: int, entry: UserTitle | None, view: str
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request,
        "tracking/_entry_controls.html",
        {
            "title_id": title_id,
            "entry": entry,
            "view": view,
            "rating_oob": view == "title",
            "note_oob": view == "title",
        },
    )
    response.headers["HX-Trigger"] = LIST_CHANGED_EVENT
    return response


def bad_request(request: Request, message: str) -> HTMLResponse:
    return render_error(request, status.HTTP_400_BAD_REQUEST, "Некоректний запит", message)


def not_found(request: Request) -> HTMLResponse:
    return render_error(
        request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такого тайтлу немає у вашому списку."
    )


def parse_status(value: str) -> ListStatus | None:
    try:
        return ListStatus(value)
    except ValueError:
        return None


def form_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def parse_rating(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    if not value.isdigit():
        raise InvalidRatingError(value)
    return int(value)


@router.get("/list", response_class=HTMLResponse)
async def my_list(
    request: Request, user: RequiredUser, session: DbSession, filters: Filters
) -> HTMLResponse:
    entries = await list_entries(session, user.id, filters)
    followed = [
        entry.title_id
        for entry in entries
        if entry.title.is_series and entry.status is not ListStatus.DROPPED
    ]
    context = {
        "entries": entries,
        "rewatches": await rewatch_counts(session, user.id, [entry.title_id for entry in entries]),
        "news": await season_news(session, followed, utc_today()),
        "counts": await count_by_status(session, user.id),
        "genres": await list_genres(session, user.id),
        "sorts": list(ListSort),
        **filters_context(filters),
    }
    return templates.TemplateResponse(request, "tracking/list.html", context)


@router.get("/list/tabs", response_class=HTMLResponse)
async def list_tabs(
    request: Request, user: RequiredUser, session: DbSession, filters: Filters
) -> HTMLResponse:
    context = {"counts": await count_by_status(session, user.id), **filters_context(filters)}
    return templates.TemplateResponse(request, "tracking/_list_tabs.html", context)


@router.post("/list/{title_id}", dependencies=[Depends(csrf_protect)], response_model=None)
async def add_title(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: int,
    view: View = "title",
    status_value: Annotated[str, Form(alias="status")] = ListStatus.PLANNED.value,
) -> Response:
    list_status = parse_status(status_value)
    if list_status is None:
        return bad_request(request, "Невідомий статус.")
    try:
        entry = await add_to_list(session, user.id, title_id, list_status)
    except TitleNotFoundError:
        return render_error(
            request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такого тайтлу немає в каталозі."
        )
    await session.commit()
    if not is_htmx(request):
        return RedirectResponse(f"/titles/{title_id}", status_code=status.HTTP_303_SEE_OTHER)
    return controls_response(request, title_id, entry, view)


@router.patch("/list/{title_id}", dependencies=[Depends(csrf_protect)], response_model=None)
async def change_entry(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: int,
    view: View = "title",
) -> Response:
    form = await request.form()
    status_value = form_text(form.get("status"))
    rating_value = form_text(form.get("rating"))
    new_status: ListStatus | Unset = UNSET
    new_rating: int | Unset | None = UNSET
    if status_value is not None:
        parsed = parse_status(status_value)
        if parsed is None:
            return bad_request(request, "Невідомий статус.")
        new_status = parsed
    if rating_value is not None:
        try:
            new_rating = parse_rating(rating_value)
        except InvalidRatingError:
            return bad_request(request, "Оцінка має бути числом від 1 до 10.")
    if isinstance(new_status, Unset) and isinstance(new_rating, Unset):
        return bad_request(request, "Немає змін.")
    try:
        entry = await update_entry(session, user.id, title_id, status=new_status, rating=new_rating)
    except EntryNotFoundError:
        return not_found(request)
    except InvalidRatingError:
        return bad_request(request, "Оцінка має бути числом від 1 до 10.")
    await session.commit()
    return controls_response(request, title_id, entry, view)


@router.post("/list/{title_id}/rating", dependencies=[Depends(csrf_protect)], response_model=None)
async def change_rating(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: int,
    rating_value: Annotated[str, Form(alias="rating")] = "",
) -> Response:
    try:
        entry = await rate_title(session, user.id, title_id, parse_rating(rating_value))
    except InvalidRatingError:
        return bad_request(request, "Оцінка має бути числом від 1 до 10.")
    except TitleNotFoundError:
        return render_error(
            request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такого тайтлу немає в каталозі."
        )
    await session.commit()
    response = templates.TemplateResponse(
        request,
        "tracking/_rating.html",
        {"title_id": title_id, "entry": entry, "view": "title", "controls_oob": True},
    )
    response.headers["HX-Trigger"] = LIST_CHANGED_EVENT
    return response


@router.post("/list/{title_id}/note", dependencies=[Depends(csrf_protect)], response_model=None)
async def change_note(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: int,
    note: Annotated[str, Form()] = "",
) -> Response:
    try:
        entry = await save_note(session, user.id, title_id, note)
    except NoteTooLongError:
        return bad_request(request, f"Нотатка може містити до {NOTE_MAX_LENGTH} символів.")
    except TitleNotFoundError:
        return render_error(
            request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такого тайтлу немає в каталозі."
        )
    await session.commit()
    response = templates.TemplateResponse(
        request,
        "tracking/_note.html",
        {"title_id": title_id, "entry": entry, "view": "title", "controls_oob": True},
    )
    response.headers["HX-Trigger"] = LIST_CHANGED_EVENT
    return response


@router.delete("/list/{title_id}", dependencies=[Depends(csrf_protect)], response_model=None)
async def remove_title(
    request: Request, user: RequiredUser, session: DbSession, title_id: int, view: View = "title"
) -> Response:
    if not await remove_from_list(session, user.id, title_id):
        return not_found(request)
    await session.commit()
    if view == "list":
        return Response(headers={"HX-Trigger": LIST_CHANGED_EVENT})
    return controls_response(request, title_id, None, view)


async def rewatch_response(
    request: Request, session: DbSession, user_id: int, title_id: int
) -> HTMLResponse:
    entry = await get_entry(session, user_id, title_id)
    rewatches = await list_rewatches(session, entry.id) if entry else []
    context = {"title_id": title_id, "entry": entry, "rewatches": rewatches}
    return templates.TemplateResponse(request, "tracking/_rewatch.html", context)


@router.get("/titles/{title_id}/rewatches", response_class=HTMLResponse)
async def rewatches_block(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: Annotated[int, Path(gt=0)],
) -> HTMLResponse:
    return await rewatch_response(request, session, user.id, title_id)


@router.post(
    "/list/{title_id}/rewatches", dependencies=[Depends(csrf_protect)], response_model=None
)
async def log_rewatch(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: Annotated[int, Path(gt=0)],
    watched_on: Annotated[str, Form(max_length=10)] = "",
) -> Response:
    today = utc_today()
    try:
        day = date.fromisoformat(watched_on) if watched_on.strip() else today
    except ValueError:
        return bad_request(request, "Некоректна дата перегляду.")
    try:
        await add_rewatch(session, user.id, title_id, day, today)
    except FutureRewatchError:
        return bad_request(request, "Дата перегляду не може бути в майбутньому.")
    except EntryNotFoundError:
        return not_found(request)
    await session.commit()
    return await rewatch_response(request, session, user.id, title_id)


@router.delete(
    "/list/{title_id}/rewatches/{rewatch_id}",
    dependencies=[Depends(csrf_protect)],
    response_model=None,
)
async def delete_rewatch(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: Annotated[int, Path(gt=0)],
    rewatch_id: Annotated[int, Path(gt=0)],
) -> Response:
    if not await remove_rewatch(session, user.id, title_id, rewatch_id):
        return not_found(request)
    await session.commit()
    return await rewatch_response(request, session, user.id, title_id)
