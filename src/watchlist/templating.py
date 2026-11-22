from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from watchlist.tracking.models import NOTE_MAX_LENGTH, RATING_MAX, RATING_MIN, ListStatus

TEMPLATES_DIR = Path(__file__).parent / "templates"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
MINUTES_PER_HOUR = 60
ROUNDED_HOURS_FROM = 10
STATUS_LABELS = {
    "Returning Series": "Виходить",
    "Ended": "Завершений",
    "Canceled": "Закритий",
    "In Production": "У виробництві",
    "Planned": "Заплановано",
    "Pilot": "Пілот",
    "Released": "Вийшов",
    "Post Production": "Постпродакшн",
    "Rumored": "Чутки",
}


def app_context(request: Request) -> dict[str, Any]:
    return {
        "csrf_token": getattr(request.state, "csrf_token", ""),
        "current_user": getattr(request.state, "user", None),
        "today": datetime.now(UTC).date(),
    }


def poster_url(path: str | None, size: str = "w342") -> str | None:
    if not path:
        return None
    return f"{TMDB_IMAGE_BASE}/{size}{path}"


def format_date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def status_label(value: str | None) -> str:
    if not value:
        return ""
    return STATUS_LABELS.get(value, value)


def plural(count: int, one: str, few: str, many: str) -> str:
    tail = count % 100
    if 11 <= tail <= 14:
        word = many
    elif count % 10 == 1:
        word = one
    elif 2 <= count % 10 <= 4:
        word = few
    else:
        word = many
    return f"{count} {word}"


def format_duration(minutes: int) -> str:
    if minutes < MINUTES_PER_HOUR:
        return f"{minutes} хв"
    if minutes >= ROUNDED_HOURS_FROM * MINUTES_PER_HOUR:
        return f"{round(minutes / MINUTES_PER_HOUR)} год"
    hours, rest = divmod(minutes, MINUTES_PER_HOUR)
    return f"{hours} год {rest} хв" if rest else f"{hours} год"


templates = Jinja2Templates(directory=TEMPLATES_DIR, context_processors=[app_context])
templates.env.filters["poster_url"] = poster_url
templates.env.filters["format_date"] = format_date
templates.env.filters["status_label"] = status_label
templates.env.filters["plural"] = plural
templates.env.filters["duration"] = format_duration
templates.env.globals["list_statuses"] = list(ListStatus)
templates.env.globals["rating_values"] = list(range(RATING_MIN, RATING_MAX + 1))
templates.env.globals["note_max_length"] = NOTE_MAX_LENGTH


def render_error(request: Request, status_code: int, title: str, message: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "error.html", {"title": title, "message": message}, status_code=status_code
    )
