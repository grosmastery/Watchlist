import re

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_title, fetch_csrf_token, register_user
from watchlist.auth.models import User
from watchlist.collections.models import Collection, CollectionItem
from watchlist.collections.service import add_item, create_collection, list_collections
from watchlist.templating import plural

HTMX = {"HX-Request": "true"}
SHARE_LINK = re.compile(r'value="http://test(/c/[\w-]+)"')


async def login(client: AsyncClient, session: AsyncSession, username: str = "viewer") -> int:
    await register_user(client, email=f"{username}@example.com", username=username)
    user_id = await session.scalar(select(User.id).where(User.username == username))
    assert user_id is not None
    return user_id


async def csrf(client: AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": await fetch_csrf_token(client, "/")}


async def new_collection(client: AsyncClient, name: str = "На Хелловін", **extra: str) -> int:
    response = await client.post(
        "/collections", data={"name": name, **extra}, headers=await csrf(client)
    )
    assert response.status_code == 303
    return int(response.headers["location"].rsplit("/", 1)[1])


async def item_order(session: AsyncSession, collection_id: int) -> list[int]:
    rows = await session.scalars(
        select(CollectionItem.title_id)
        .where(CollectionItem.collection_id == collection_id)
        .order_by(CollectionItem.position)
    )
    return list(rows)


async def test_collections_require_login(client: AsyncClient) -> None:
    response = await client.get("/collections")

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


async def test_create_collection_and_open_it(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)

    collection_id = await new_collection(
        client, name="  На   Хелловін ", description="Страшне на вечір"
    )

    page = (await client.get(f"/collections/{collection_id}")).text
    assert "На Хелловін" in page
    assert "Страшне на вечір" in page
    assert "Добірка поки порожня" in page
    assert "На Хелловін" in (await client.get("/collections")).text


async def test_create_requires_name(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)

    response = await client.post("/collections", data={"name": "   "}, headers=await csrf(client))

    assert response.status_code == 422
    assert "Вкажіть назву добірки" in response.text
    assert await db_session.scalar(select(Collection.id)) is None


async def test_create_requires_csrf(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)

    response = await client.post("/collections", data={"name": "Без токена"})

    assert response.status_code == 403


async def test_edit_collection(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)

    response = await client.post(
        f"/collections/{collection_id}/edit",
        data={"name": "Різдво", "description": "Затишне"},
        headers=await csrf(client),
    )

    assert response.status_code == 303
    page = (await client.get(f"/collections/{collection_id}")).text
    assert "Різдво" in page
    assert "Затишне" in page


async def test_edit_rejects_long_description(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)

    response = await client.post(
        f"/collections/{collection_id}/edit",
        data={"name": "Різдво", "description": "x" * 1001},
        headers=await csrf(client),
    )

    assert response.status_code == 422
    assert "Опис може містити до 1000 символів" in response.text


async def test_delete_collection(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)

    response = await client.post(f"/collections/{collection_id}/delete", headers=await csrf(client))

    assert response.headers["location"] == "/collections"
    assert (await client.get(f"/collections/{collection_id}")).status_code == 404


async def test_title_picker_adds_and_removes(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session, name="Воно")
    collection_id = await new_collection(client)
    headers = {**HTMX, **await csrf(client)}

    added = await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)

    assert "checked" in added.text
    assert f'hx-delete="/titles/{title_id}/collections/{collection_id}"' in added.text
    assert "Воно" in (await client.get(f"/collections/{collection_id}")).text

    removed = await client.delete(
        f"/titles/{title_id}/collections/{collection_id}", headers=headers
    )

    assert f'hx-put="/titles/{title_id}/collections/{collection_id}"' in removed.text
    assert await item_order(db_session, collection_id) == []


async def test_adding_twice_keeps_one_item(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session)
    collection_id = await new_collection(client)
    headers = await csrf(client)

    await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)
    await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)

    assert await item_order(db_session, collection_id) == [title_id]


async def test_create_from_title_page(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session, name="Сяйво")

    response = await client.post(
        f"/titles/{title_id}/collections",
        data={"name": "Кінг"},
        headers={**HTMX, **await csrf(client)},
    )

    assert "Кінг" in response.text
    assert "checked" in response.text
    collection_id = await db_session.scalar(select(Collection.id).where(Collection.name == "Кінг"))
    assert collection_id is not None
    assert await item_order(db_session, collection_id) == [title_id]


async def test_create_from_title_page_shows_error(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session)

    response = await client.post(
        f"/titles/{title_id}/collections", data={"name": ""}, headers=await csrf(client)
    )

    assert "Вкажіть назву добірки" in response.text
    assert await db_session.scalar(select(Collection.id)) is None


async def test_title_page_loads_picker(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session)

    page = (await client.get(f"/titles/{title_id}")).text
    picker = (await client.get(f"/titles/{title_id}/collections", headers=HTMX)).text

    assert f'hx-get="/titles/{title_id}/collections"' in page
    assert "До добірки" in picker


async def test_move_and_remove_items(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    first = await create_title(db_session, name="Перший", tmdb_id=1)
    second = await create_title(db_session, name="Другий", tmdb_id=2)
    third = await create_title(db_session, name="Третій", tmdb_id=3)
    collection_id = await new_collection(client)
    headers = {**HTMX, **await csrf(client)}
    for title_id in (first, second, third):
        await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)

    await client.post(
        f"/collections/{collection_id}/items/{third}/move",
        data={"direction": "up"},
        headers=headers,
    )
    await client.post(
        f"/collections/{collection_id}/items/{first}/move",
        data={"direction": "up"},
        headers=headers,
    )

    assert await item_order(db_session, collection_id) == [first, third, second]

    response = await client.delete(f"/collections/{collection_id}/items/{third}", headers=headers)

    assert "2 тайтли" in response.text
    assert await item_order(db_session, collection_id) == [first, second]


async def test_collections_are_private_to_owner(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session, "owner")
    title_id = await create_title(db_session)
    collection_id = await new_collection(client)
    await client.post("/logout", data={"csrf_token": await fetch_csrf_token(client, "/")})
    await login(client, db_session, "stranger")
    headers = await csrf(client)

    page = await client.get(f"/collections/{collection_id}")
    edit = await client.post(
        f"/collections/{collection_id}/edit", data={"name": "Моє"}, headers=headers
    )
    add = await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)
    remove = await client.post(f"/collections/{collection_id}/delete", headers=headers)

    assert page.status_code == 404
    assert edit.status_code == 404
    assert add.status_code == 404
    assert remove.status_code == 404
    assert f'href="/collections/{collection_id}"' not in (await client.get("/collections")).text
    assert await item_order(db_session, collection_id) == []


async def test_share_by_link_for_guests(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session, name="Дюна", title_type="movie")
    collection_id = await new_collection(client, description="Пустеля")
    headers = {**HTMX, **await csrf(client)}
    await client.put(f"/titles/{title_id}/collections/{collection_id}", headers=headers)

    share = await client.post(
        f"/collections/{collection_id}/visibility", data={"visibility": "link"}, headers=headers
    )
    match = SHARE_LINK.search(share.text)
    assert match is not None
    path = match.group(1)
    await client.post("/logout", data={"csrf_token": await fetch_csrf_token(client, "/")})

    response = await client.get(path)

    assert response.status_code == 200
    assert "Дюна" in response.text
    assert "Пустеля" in response.text
    assert "viewer" in response.text
    assert 'href="/tmdb/movie/1"' in response.text
    assert response.headers["X-Robots-Tag"] == "noindex"


async def test_private_collection_link_is_closed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)
    token = await db_session.scalar(
        select(Collection.share_token).where(Collection.id == collection_id)
    )

    assert (await client.get(f"/c/{token}")).status_code == 404


async def test_new_link_revokes_old_one(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)
    headers = {**HTMX, **await csrf(client)}
    shared = await client.post(
        f"/collections/{collection_id}/visibility", data={"visibility": "link"}, headers=headers
    )
    old = SHARE_LINK.search(shared.text)
    assert old is not None

    renewed = await client.post(f"/collections/{collection_id}/link", headers=headers)
    new = SHARE_LINK.search(renewed.text)

    assert new is not None
    assert new.group(1) != old.group(1)
    assert (await client.get(old.group(1))).status_code == 404
    assert (await client.get(new.group(1))).status_code == 200


async def test_unknown_visibility_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    collection_id = await new_collection(client)

    response = await client.post(
        f"/collections/{collection_id}/visibility",
        data={"visibility": "public"},
        headers=await csrf(client),
    )

    assert response.status_code == 400


async def test_list_shows_covers_and_counts(db_session: AsyncSession) -> None:
    await register_user_direct(db_session)
    user_id = await db_session.scalar(select(User.id))
    assert user_id is not None
    full = await create_collection(db_session, user_id, "Повна")
    empty = await create_collection(db_session, user_id, "Порожня")
    for tmdb_id in range(1, 6):
        title_id = await create_title(db_session, name=f"Т{tmdb_id}", tmdb_id=tmdb_id)
        await add_item(db_session, user_id, full.id, title_id)

    summaries = {item.collection.id: item for item in await list_collections(db_session, user_id)}

    assert summaries[full.id].count == 5
    assert len(summaries[full.id].covers) == 4
    assert summaries[empty.id].count == 0
    assert summaries[empty.id].covers == []


async def register_user_direct(session: AsyncSession) -> None:
    session.add(User(email="direct@example.com", username="direct", password_hash="x"))
    await session.flush()


def test_plural_follows_ukrainian_rules() -> None:
    assert plural(1, "тайтл", "тайтли", "тайтлів") == "1 тайтл"
    assert plural(3, "тайтл", "тайтли", "тайтлів") == "3 тайтли"
    assert plural(5, "тайтл", "тайтли", "тайтлів") == "5 тайтлів"
    assert plural(12, "тайтл", "тайтли", "тайтлів") == "12 тайтлів"
    assert plural(21, "тайтл", "тайтли", "тайтлів") == "21 тайтл"
    assert plural(0, "тайтл", "тайтли", "тайтлів") == "0 тайтлів"
