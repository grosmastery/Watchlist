from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_title
from tests.test_tracking_routes import csrf_headers, login
from watchlist.tracking.models import ListStatus
from watchlist.tracking.progress import utc_today
from watchlist.tracking.service import add_to_list


def rewatch_id_from(html: str, title_id: int) -> str:
    return html.split(f"/list/{title_id}/rewatches/")[1].split('"')[0]


async def test_block_is_empty_until_title_is_completed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.WATCHING)

    response = await client.get(f"/titles/{title_id}/rewatches")

    assert f'id="rewatch-{title_id}"' in response.text
    assert "Переглянув ще раз" not in response.text


async def test_completed_title_offers_rewatch(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)

    response = await client.get(f"/titles/{title_id}/rewatches")

    assert "1 раз" in response.text
    assert "Переглянув ще раз" in response.text
    assert f'max="{utc_today().isoformat()}"' in response.text


async def test_rewatches_are_counted_and_shown_in_list(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    headers = await csrf_headers(client)

    await client.post(f"/list/{title_id}/rewatches", data={"watched_on": ""}, headers=headers)
    response = await client.post(
        f"/list/{title_id}/rewatches", data={"watched_on": "2025-03-14"}, headers=headers
    )

    assert response.status_code == 200
    assert "3 рази" in response.text
    assert "14.03.2025" in response.text
    assert utc_today().strftime("%d.%m.%Y") in response.text
    assert "×3" in (await client.get("/list")).text


async def test_rewatch_stays_visible_after_status_change(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    headers = await csrf_headers(client)
    await client.post(f"/list/{title_id}/rewatches", headers=headers)
    await client.patch(f"/list/{title_id}", data={"status": "watching"}, headers=headers)

    response = await client.get(f"/titles/{title_id}/rewatches")

    assert "2 рази" in response.text


async def test_future_or_broken_date_is_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    headers = await csrf_headers(client)
    tomorrow = (utc_today() + timedelta(days=1)).isoformat()

    future = await client.post(
        f"/list/{title_id}/rewatches", data={"watched_on": tomorrow}, headers=headers
    )
    broken = await client.post(
        f"/list/{title_id}/rewatches", data={"watched_on": "14.03.2025"}, headers=headers
    )

    assert future.status_code == 400
    assert broken.status_code == 400


async def test_rewatch_needs_title_in_list(client: AsyncClient, db_session: AsyncSession) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session)

    response = await client.post(f"/list/{title_id}/rewatches", headers=await csrf_headers(client))

    assert response.status_code == 404


async def test_rewatch_requires_csrf(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)

    response = await client.post(f"/list/{title_id}/rewatches")

    assert response.status_code == 403


async def test_delete_rewatch(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id = await login(client, db_session)
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    headers = await csrf_headers(client)
    created = await client.post(
        f"/list/{title_id}/rewatches", data={"watched_on": "2025-03-14"}, headers=headers
    )
    rewatch_id = rewatch_id_from(created.text, title_id)

    response = await client.delete(f"/list/{title_id}/rewatches/{rewatch_id}", headers=headers)
    again = await client.delete(f"/list/{title_id}/rewatches/{rewatch_id}", headers=headers)

    assert "1 раз" in response.text
    assert "14.03.2025" not in response.text
    assert again.status_code == 404


async def test_other_user_cannot_delete_rewatch(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user_id = await login(client, db_session, "first")
    title_id = await create_title(db_session)
    await add_to_list(db_session, user_id, title_id, ListStatus.COMPLETED)
    created = await client.post(f"/list/{title_id}/rewatches", headers=await csrf_headers(client))
    rewatch_id = rewatch_id_from(created.text, title_id)
    token = (await csrf_headers(client))["X-CSRF-Token"]
    await client.post("/logout", data={"csrf_token": token})
    other_id = await login(client, db_session, "second")
    await add_to_list(db_session, other_id, title_id, ListStatus.COMPLETED)

    response = await client.delete(
        f"/list/{title_id}/rewatches/{rewatch_id}", headers=await csrf_headers(client)
    )

    assert response.status_code == 404


async def test_title_page_loads_rewatch_block(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await login(client, db_session)
    title_id = await create_title(db_session)

    response = await client.get(f"/titles/{title_id}")

    assert f'hx-get="/titles/{title_id}/rewatches"' in response.text
    assert f'hx-get="/titles/{title_id}/hide"' in response.text
