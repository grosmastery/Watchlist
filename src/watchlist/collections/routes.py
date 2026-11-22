from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, Path, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from watchlist.auth.dependencies import CurrentUser, DbSession, RequiredUser
from watchlist.catalog.models import Title
from watchlist.collections.models import DESCRIPTION_MAX_LENGTH, NAME_MAX_LENGTH, Visibility
from watchlist.collections.service import (
    COLLECTIONS_LIMIT,
    ITEMS_LIMIT,
    CollectionLimitError,
    CollectionNotFoundError,
    InvalidCollectionError,
    TitleNotFoundError,
    add_item,
    create_collection,
    delete_collection,
    get_own_collection,
    get_shared_collection,
    list_collections,
    move_item,
    picker_options,
    regenerate_link,
    remove_item,
    set_visibility,
    update_collection,
)
from watchlist.csrf import csrf_protect
from watchlist.templating import render_error, templates

router = APIRouter(tags=["collections"])

CSRF = [Depends(csrf_protect)]
CollectionId = Annotated[int, Path(gt=0)]
TitleId = Annotated[int, Path(gt=0)]
LIMIT_MESSAGE = (
    f"Можна мати до {COLLECTIONS_LIMIT} добірок і до {ITEMS_LIMIT} тайтлів в одній добірці."
)

templates.env.globals["collection_name_max"] = NAME_MAX_LENGTH
templates.env.globals["collection_description_max"] = DESCRIPTION_MAX_LENGTH


def not_found(request: Request) -> HTMLResponse:
    return render_error(
        request, status.HTTP_404_NOT_FOUND, "Не знайдено", "Такої добірки не існує."
    )


def limit_reached(request: Request) -> HTMLResponse:
    return render_error(request, status.HTTP_400_BAD_REQUEST, "Забагато", LIMIT_MESSAGE)


def share_url(request: Request, path: str) -> str:
    return f"{str(request.base_url).rstrip('/')}{path}"


async def render_detail(
    request: Request,
    session: DbSession,
    user_id: int,
    collection_id: int,
    *,
    errors: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
    status_code: int = status.HTTP_200_OK,
) -> HTMLResponse:
    try:
        collection = await get_own_collection(session, user_id, collection_id, with_items=True)
    except CollectionNotFoundError:
        return not_found(request)
    context: dict[str, Any] = {
        "collection": collection,
        "share_url": share_url(request, collection.share_path),
        "errors": errors or {},
        "form": form or {"name": collection.name, "description": collection.description},
    }
    return templates.TemplateResponse(
        request, "collections/detail.html", context, status_code=status_code
    )


async def render_items(
    request: Request, session: DbSession, user_id: int, collection_id: int
) -> HTMLResponse:
    try:
        collection = await get_own_collection(session, user_id, collection_id, with_items=True)
    except CollectionNotFoundError:
        return not_found(request)
    return templates.TemplateResponse(
        request, "collections/_items.html", {"collection": collection}
    )


async def render_share(
    request: Request, session: DbSession, user_id: int, collection_id: int
) -> HTMLResponse:
    collection = await get_own_collection(session, user_id, collection_id)
    context = {"collection": collection, "share_url": share_url(request, collection.share_path)}
    return templates.TemplateResponse(request, "collections/_share.html", context)


async def render_picker(
    request: Request,
    session: DbSession,
    user_id: int,
    title_id: int,
    *,
    is_open: bool = False,
    error: str | None = None,
) -> HTMLResponse:
    context = {
        "title_id": title_id,
        "options": await picker_options(session, user_id, title_id),
        "is_open": is_open,
        "error": error,
    }
    return templates.TemplateResponse(request, "collections/_picker.html", context)


@router.get("/collections", response_class=HTMLResponse)
async def collections_page(
    request: Request, user: RequiredUser, session: DbSession
) -> HTMLResponse:
    context = {
        "summaries": await list_collections(session, user.id),
        "errors": {},
        "form": {"name": "", "description": ""},
    }
    return templates.TemplateResponse(request, "collections/index.html", context)


@router.post("/collections", dependencies=CSRF, response_model=None)
async def create(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    name: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
) -> Response:
    try:
        collection = await create_collection(session, user.id, name, description)
    except CollectionLimitError:
        return limit_reached(request)
    except InvalidCollectionError as invalid:
        context = {
            "summaries": await list_collections(session, user.id),
            "errors": invalid.errors,
            "form": {"name": name, "description": description},
        }
        return templates.TemplateResponse(
            request,
            "collections/index.html",
            context,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    await session.commit()
    return RedirectResponse(f"/collections/{collection.id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/collections/{collection_id}", response_class=HTMLResponse)
async def collection_page(
    request: Request, user: RequiredUser, session: DbSession, collection_id: CollectionId
) -> HTMLResponse:
    return await render_detail(request, session, user.id, collection_id)


@router.post("/collections/{collection_id}/edit", dependencies=CSRF, response_model=None)
async def edit(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    collection_id: CollectionId,
    name: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
) -> Response:
    try:
        await update_collection(session, user.id, collection_id, name, description)
    except CollectionNotFoundError:
        return not_found(request)
    except InvalidCollectionError as invalid:
        return await render_detail(
            request,
            session,
            user.id,
            collection_id,
            errors=invalid.errors,
            form={"name": name, "description": description},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    await session.commit()
    return RedirectResponse(f"/collections/{collection_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/collections/{collection_id}/delete", dependencies=CSRF, response_model=None)
async def delete(
    request: Request, user: RequiredUser, session: DbSession, collection_id: CollectionId
) -> Response:
    try:
        await delete_collection(session, user.id, collection_id)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return RedirectResponse("/collections", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/collections/{collection_id}/visibility", dependencies=CSRF, response_model=None)
async def change_visibility(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    collection_id: CollectionId,
    visibility: Annotated[Visibility, Form()],
) -> Response:
    try:
        await set_visibility(session, user.id, collection_id, visibility)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return await render_share(request, session, user.id, collection_id)


@router.post("/collections/{collection_id}/link", dependencies=CSRF, response_model=None)
async def new_link(
    request: Request, user: RequiredUser, session: DbSession, collection_id: CollectionId
) -> Response:
    try:
        await regenerate_link(session, user.id, collection_id)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return await render_share(request, session, user.id, collection_id)


@router.delete("/collections/{collection_id}/items/{title_id}", dependencies=CSRF)
async def remove_from_collection(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    collection_id: CollectionId,
    title_id: TitleId,
) -> HTMLResponse:
    try:
        await remove_item(session, user.id, collection_id, title_id)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return await render_items(request, session, user.id, collection_id)


@router.post("/collections/{collection_id}/items/{title_id}/move", dependencies=CSRF)
async def move(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    collection_id: CollectionId,
    title_id: TitleId,
    direction: Annotated[Literal["up", "down"], Form()],
) -> HTMLResponse:
    try:
        await move_item(session, user.id, collection_id, title_id, direction)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return await render_items(request, session, user.id, collection_id)


@router.get("/titles/{title_id}/collections", response_class=HTMLResponse)
async def picker(
    request: Request, user: RequiredUser, session: DbSession, title_id: TitleId
) -> HTMLResponse:
    return await render_picker(request, session, user.id, title_id)


@router.post("/titles/{title_id}/collections", dependencies=CSRF)
async def create_from_title(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: TitleId,
    name: Annotated[str, Form()] = "",
) -> HTMLResponse:
    if await session.get(Title, title_id) is None:
        return not_found(request)
    try:
        collection = await create_collection(session, user.id, name)
    except InvalidCollectionError as invalid:
        return await render_picker(
            request, session, user.id, title_id, is_open=True, error=invalid.errors["name"]
        )
    except CollectionLimitError:
        return await render_picker(
            request, session, user.id, title_id, is_open=True, error=LIMIT_MESSAGE
        )
    await add_item(session, user.id, collection.id, title_id)
    await session.commit()
    return await render_picker(request, session, user.id, title_id, is_open=True)


@router.put("/titles/{title_id}/collections/{collection_id}", dependencies=CSRF)
async def include_title(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: TitleId,
    collection_id: CollectionId,
) -> HTMLResponse:
    try:
        await add_item(session, user.id, collection_id, title_id)
    except (CollectionNotFoundError, TitleNotFoundError):
        return not_found(request)
    except CollectionLimitError:
        return await render_picker(
            request, session, user.id, title_id, is_open=True, error=LIMIT_MESSAGE
        )
    await session.commit()
    return await render_picker(request, session, user.id, title_id, is_open=True)


@router.delete("/titles/{title_id}/collections/{collection_id}", dependencies=CSRF)
async def exclude_title(
    request: Request,
    user: RequiredUser,
    session: DbSession,
    title_id: TitleId,
    collection_id: CollectionId,
) -> HTMLResponse:
    try:
        await remove_item(session, user.id, collection_id, title_id)
    except CollectionNotFoundError:
        return not_found(request)
    await session.commit()
    return await render_picker(request, session, user.id, title_id, is_open=True)


@router.get("/c/{token}", response_class=HTMLResponse)
async def shared_collection(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    token: Annotated[str, Path(min_length=10, max_length=40, pattern=r"^[\w-]+$")],
) -> HTMLResponse:
    try:
        collection = await get_shared_collection(session, token)
    except CollectionNotFoundError:
        return not_found(request)
    context = {
        "collection": collection,
        "is_owner": user is not None and user.id == collection.user_id,
    }
    response = templates.TemplateResponse(request, "collections/shared.html", context)
    response.headers["X-Robots-Tag"] = "noindex"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
