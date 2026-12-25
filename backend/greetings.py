from __future__ import annotations

import logging
import time

import httpx
from sqlalchemy import select

from backend.settings import get_settings
from cogs.teaser import NEW_YEAR_LOCAL, new_year_deliver_at, parse_tz_offset_minutes
from database import AsyncSessionLocal
from models import NewYearGreeting

logger = logging.getLogger(__name__)

DISCORD_API = "https://discord.com/api/v10"
_CACHE_TTL = 120.0

_cache: dict = {"at": 0.0, "items": []}


class GreetingError(Exception):
    """Ошибка оформления поздравления с текстом для пользователя."""


def _avatar_url(user_id: int, avatar: str | None) -> str:
    if avatar:
        return f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png?size=64"
    index = (user_id >> 22) % 6
    return f"https://cdn.discordapp.com/embed/avatars/{index}.png"


async def guild_members() -> list[dict]:
    """Живые участники сервера для списка получателей (кэш на 120 секунд)."""
    settings = get_settings()
    now = time.monotonic()
    if now - _cache["at"] < _CACHE_TTL and _cache["items"]:
        return list(_cache["items"])

    if not settings.discord_bot_token:
        return list(_cache["items"])

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{DISCORD_API}/guilds/{settings.guild_id}/members",
                params={"limit": "1000"},
                headers={"Authorization": f"Bot {settings.discord_bot_token}"},
            )
            resp.raise_for_status()
            raw_members = resp.json()
    except Exception:
        logger.exception("cannot fetch guild members")
        return list(_cache["items"])

    items: list[dict] = []
    for raw in raw_members:
        user = raw.get("user") or {}
        if not user.get("id") or user.get("bot"):
            continue
        uid = int(user["id"])
        items.append(
            {
                "id": uid,
                "name": user.get("global_name") or user.get("username") or str(uid),
                "username": user.get("username") or "",
                "avatar_url": _avatar_url(uid, user.get("avatar")),
            }
        )
    items.sort(key=lambda m: m["name"].casefold())
    _cache.update(at=now, items=items)
    return list(items)


async def create_greeting(
    author_id: int,
    recipient_id: int,
    tz: str,
    body: str,
    anonymous: bool,
) -> NewYearGreeting:
    text = (body or "").strip()
    if not text:
        raise GreetingError("Поздравление пустое.")
    if len(text) > 2000:
        raise GreetingError("Поздравление длиннее 2000 символов.")
    if recipient_id <= 0:
        raise GreetingError("Не выбран получатель.")
    if recipient_id == author_id:
        raise GreetingError("Поздравление нужно оформить другому жителю.")

    offset = parse_tz_offset_minutes(tz or "")
    if offset is None:
        raise GreetingError(
            "Не понял часовой пояс. Примеры: `+3`, `UTC-5:30`, `Europe/Moscow`, `МСК`."
        )

    members = await guild_members()
    settings = get_settings()
    if members and not any(m["id"] == recipient_id for m in members):
        raise GreetingError("Этого участника нет на сервере Убежища.")
    if not members and settings.discord_bot_token:
        raise GreetingError("Не удалось получить список участников. Попробуй позже.")

    greeting = NewYearGreeting(
        author_discord_id=author_id,
        recipient_discord_id=recipient_id,
        recipient_tz=(tz or "").strip()[:64],
        utc_offset_minutes=offset,
        body=text,
        anonymous=bool(anonymous),
        deliver_at=new_year_deliver_at(offset),
    )
    async with AsyncSessionLocal() as db:
        db.add(greeting)
        await db.commit()
        await db.refresh(greeting)
    return greeting


async def my_greetings(author_id: int) -> list[NewYearGreeting]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(NewYearGreeting)
                .where(NewYearGreeting.author_discord_id == author_id)
                .order_by(NewYearGreeting.id.desc())
            )
        ).scalars().all()
        return list(rows)


def greeting_items(rows: list[NewYearGreeting], members: list[dict]) -> list[dict]:
    names = {m["id"]: m["name"] for m in members}
    items = []
    for row in rows:
        items.append(
            {
                "id": row.id,
                "recipient_id": row.recipient_discord_id,
                "recipient_name": names.get(row.recipient_discord_id),
                "tz": row.recipient_tz,
                "body": row.body,
                "anonymous": bool(row.anonymous),
                "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
                "deliver_at": row.deliver_at.isoformat() + "Z" if row.deliver_at else None,
                "delivered_at": (
                    row.delivered_at.isoformat() + "Z" if row.delivered_at else None
                ),
            }
        )
    return items


def deliver_at_iso() -> str:
    return NEW_YEAR_LOCAL.isoformat()
