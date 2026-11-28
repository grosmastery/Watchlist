import respx
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_title
from tests.test_home import film, mock_genres, page
from tests.test_similar import tv
from tests.test_tracking_routes import csrf_headers, login
from watchlist.tracking.models import ListStatus
from watchlist.tracking.service import add_to_list

HTMX = {"HX-Request": "true"}


def hide_data(tmdb_id: int, media_type: str = "movie", **extra: str) -> dict[str, str | int]:
    return {
        "media_type": media_type,
        "tmdb_id": tmdb_id,
        "name": f"Тайтл {tmdb_id}",
        "poster_path": f"/{tmdb_id}.jpg",
        "subtitle": "Фільм · 2020",
        **extra,
    }


async def test_hidden_page_requires_login(client: AsyncClient) -> None:
    response = await client.get("/hidden")

    assert response.status_code == 303


async def test_hidden_card_disappears_from_feed(
    client: AsyncClient, db_session: AsyncSession, tmdb_mock: respx.MockRouter
) -> None:
    await login(client, db_session)
    tmdb_mock.get("/discover/movie").mock(
        return_value=page(film(1, "Перший фільм"), film(2, "Другий фільм"))
    )
    before = await client.get("/home/new", params={"tab": "movies"}, headers=HTMX)

    hidden = await client.post("/hidden", data=hide_data(1), headers=await csrf_headers(client))
    after = await client.get("/home/new", params={"tab": "movies"}, headers=HTMX)

    assert 'hx-post="/hidden"' in before.text
    assert hidden.status_code == 200
    assert "Перший фільм" not in after.text
    assert "Другий фільм" in after.text
    assert "Тайтл 1" in (await client.get("/hidden")).text


async def test_guest_feed_has_no_hide_button(
    client: AsyncClient, tmdb_mock: respx.MockRouter
) -> None:
    tmdb_mock.get("/discover/movie").mock(return_value=page(film(1, "Перший фільм")))

    response = await client.get("/home/new", params={"tab": "movies"}, headers=HTMX)

    assert "Перший фільм" in response.text
    assert 'hx-post="/hidden"' not in response.text


async def test_hide_accepts_card_without_poster(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)

    response = await client.post(
        "/hidden", data=hide_data(1, poster_path=""), headers=await csrf_headers(client)
    )

    assert response.status_code == 200


async def test_hide_rejects_foreign_poster_path(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)

    response = await client.post(
        "/hidden", data=hide_data(1, poster_path="/../evil"), headers=await csrf_headers(client)
    )

    assert response.status_code == 400


async def test_hide_requires_csrf(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)

    response = await client.post("/hidden", data=hide_data(1))

    assert response.status_code == 403


async def test_hidden_title_is_left_out_of_swipes_and_similar(
    client: AsyncClient, db_session: AsyncSession, tmdb_mock: respx.MockRouter
) -> None:
    await login(client, db_session)
    mock_genres(tmdb_mock)
    title_id = await create_title(db_session, tmdb_id=5)
    await client.post("/hidden", data=hide_data(6, "tv"), headers=await csrf_headers(client))
    tmdb_mock.get("/tv/5/recommendations").mock(
        return_value=page(tv(6, "Прихований"), tv(7, "Видимий"))
    )
    tmdb_mock.get("/discover/tv").mock(
        return_value=page(tv(6, "Прихований", vote_count=500), tv(7, "Видимий", vote_count=500))
    )

    similar = await client.get(f"/titles/{title_id}/similar", headers=HTMX)
    deck = await client.get("/swipe/deck", params={"types": "series"}, headers=HTMX)

    assert "Видимий" in similar.text
    assert "Прихований" not in similar.text
    assert "Видимий" in deck.text
    assert "Прихований" not in deck.text


async def test_unhide_returns_title(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    headers = await csrf_headers(client)
    await client.post("/hidden", data=hide_data(1), headers=headers)
    await client.post("/hidden", data=hide_data(2), headers=headers)

    first = await client.delete("/hidden/movie/1", headers=headers)
    second = await client.delete("/hidden/movie/2", headers=headers)

    assert "HX-Refresh" not in first.headers
    assert second.headers["HX-Refresh"] == "true"
    assert "Прихованих тайтлів немає" in (await client.get("/hidden")).text


async def test_hidden_list_is_private(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session, "first")
    await client.post("/hidden", data=hide_data(1), headers=await csrf_headers(client))
    token = (await csrf_headers(client))["X-CSRF-Token"]
    await client.post("/logout", data={"csrf_token": token})
    await login(client, db_session, "second")

    assert "Тайтл 1" not in (await client.get("/hidden")).text


async def test_title_page_hide_and_unhide(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session, name="Нудний серіал", tmdb_id=9)
    headers = await csrf_headers(client)

    offer = await client.get(f"/titles/{title_id}/hide")
    hidden = await client.post(f"/titles/{title_id}/hide", headers=headers)
    listed = (await client.get("/hidden")).text
    restored = await client.delete(f"/titles/{title_id}/hide", headers=headers)

    assert "Не цікавить" in offer.text
    assert "Приховано" in hidden.text
    assert "Нудний серіал" in listed
    assert 'href="/tmdb/tv/9"' in listed
    assert "Не цікавить" in restored.text
    assert "Нудний серіал" not in (await client.get("/hidden")).text


async def test_title_in_list_has_no_hide_button(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.PLANNED)

    response = await client.get(f"/titles/{title_id}/hide")

    assert "Не цікавить" not in response.text
    assert f'id="hide-{title_id}"' in response.text


async def test_hide_from_missing_title_is_not_found(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)

    response = await client.post("/titles/999999/hide", headers=await csrf_headers(client))

    assert response.status_code == 404


async def test_recommendations_skip_hidden(
    client: AsyncClient, db_session: AsyncSession, tmdb_mock: respx.MockRouter
) -> None:
    user_id = await login(client, db_session)
    mock_genres(tmdb_mock)
    title_id = await create_title(db_session, tmdb_id=5)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    await client.post("/hidden", data=hide_data(6, "tv"), headers=await csrf_headers(client))
    tmdb_mock.get("/tv/5/recommendations").mock(
        return_value=page(
            tv(6, "Прихований", vote_count=500),
            *(tv(10 + index, f"Рекомендація {index}", vote_count=500) for index in range(10)),
        )
    )

    response = await client.get("/home/recommendations", headers=HTMX)

    assert "Рекомендація 0" in response.text
    assert "Прихований" not in response.text
