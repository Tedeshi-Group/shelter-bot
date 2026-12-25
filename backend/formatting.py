from __future__ import annotations

import re

SEASON_TITLES = {
    "winter": "зима",
    "spring": "весна",
    "summer": "лето",
    "autumn": "осень",
}

SEASON_GLYPHS = {
    "winter": "❄",
    "spring": "🌱",
    "summer": "☀",
    "autumn": "🍂",
}

MONTHS_GENITIVE = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

REASON_TITLES = {
    "voice": "Войс в голосовом канале",
    "message": "Сообщение в чате",
    "daily": "Дейлик выполнен",
    "role_create": "Создание своей роли",
    "role_create_refund": "Возврат за создание роли",
    "admin_add": "Начисление от администратора",
    "admin_set": "Корректировка баланса администратором",
    "admin_web": "Начисление через веб-админку",
    "admin_web_set": "Установка баланса через веб-админку",
}

REASON_KINDS = {
    "voice": "voice",
    "message": "message",
    "daily": "daily",
    "role_create": "role",
    "role_create_refund": "role",
    "admin_add": "admin",
    "admin_set": "admin",
    "admin_web": "admin",
    "admin_web_set": "admin",
}

SOURCE_TITLES = {
    "voice_session": ("Войс в голосовом канале", "voice"),
    "message": ("Сообщение в чате", "message"),
    "daily_challenge": ("Дейлик выполнен", "daily"),
    "role": ("Операция с ролью", "role"),
    "admin": ("Начисление от администратора", "admin"),
}

_CUSTOM_EMOJI_RE = re.compile(r"^<(a?):([A-Za-z0-9_]+):(\d+)>$")


def season_title(season_key: str | None) -> str:
    """«2026-winter» -> «зима 2026»."""
    if not season_key:
        return "—"
    year, sep, name = season_key.partition("-")
    if not sep or name not in SEASON_TITLES:
        return season_key
    return f"{SEASON_TITLES[name]} {year}"


def season_glyph(season_key: str | None) -> str:
    if not season_key:
        return ""
    _, sep, name = season_key.partition("-")
    return SEASON_GLYPHS.get(name, "") if sep else ""


def human_day(day: str | None) -> str:
    """«2026-12-23» -> «23 декабря»."""
    if not day:
        return ""
    try:
        _year, month, dom = (int(part) for part in day.split("-"))
        return f"{dom} {MONTHS_GENITIVE[month - 1]}"
    except (ValueError, IndexError):
        return day


def plural(number: int, forms: tuple[str, str, str]) -> str:
    """Русское склонение по числу: (минута, минуты, минут)."""
    n = abs(int(number))
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return forms[1]
    return forms[2]


def duration_human(seconds: int | None) -> str:
    seconds = int(seconds or 0)
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}ч {minutes}м"
    return f"{minutes}м"


def duration_words(seconds: int | None) -> str:
    """«1 ч 20 минут», «12 минут», «меньше минуты»."""
    seconds = int(seconds or 0)
    if seconds < 60:
        return "меньше минуты"
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    parts = []
    if hours:
        parts.append(f"{hours} ч")
    if minutes:
        parts.append(f"{minutes} {plural(minutes, ('минута', 'минуты', 'минут'))}")
    return " ".join(parts)


def currency_payload(display: str | None) -> dict:
    """Разбирает отображение валюты в структуру, понятную фронту.

    Кастомный эмодзи Discord («<:name:id>») превращается в картинку с CDN,
    всё остальное остаётся текстом.
    """
    raw = (display or "").strip()
    match = _CUSTOM_EMOJI_RE.match(raw)
    if match:
        animated, name, emoji_id = match.groups()
        ext = "gif" if animated else "webp"
        return {
            "type": "emoji",
            "name": name,
            "id": emoji_id,
            "animated": bool(animated),
            "url": f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}",
            "text": f":{name}:",
        }
    return {"type": "text", "text": raw}


def human_reason(reason: str | None, source_type: str | None = None) -> tuple[str, str]:
    """Код причины -> (человекочитаемый заголовок, тип операции)."""
    key = (reason or "").strip().lower()
    if key in REASON_TITLES:
        return REASON_TITLES[key], REASON_KINDS[key]
    src = (source_type or "").strip().lower()
    if src in SOURCE_TITLES:
        return SOURCE_TITLES[src]
    if key:
        return key.replace("_", " ").capitalize(), "other"
    return "Операция", "other"
