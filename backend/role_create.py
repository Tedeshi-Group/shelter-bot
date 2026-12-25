from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from sqlalchemy import func, select

from backend.settings import get_settings
from cogs.economy import (
    InsufficientPoints,
    add_points,
    currency_display,
    get_balance,
    spend_points,
)
from cogs.roles import (
    CONTROL_DELETE_ID,
    CONTROL_EDIT_ID,
    CONTROL_GIVE_ID,
    MAX_ROLES_PER_USER,
    ROLE_CHANNEL_ID,
    _icon_kind,
    _validate_icon,
)
from config import ROLE_CREATE_COST, ROLE_VOICE_CATEGORY_ID
from database import AsyncSessionLocal
from models import CustomRole, RoleGrant, User

logger = logging.getLogger(__name__)

DISCORD_API = "https://discord.com/api/v10"

# Биты прав — те же значения, что выставляет cogs/roles.py через PermissionOverwrite.
P_MANAGE_CHANNELS = 1 << 4
P_PRIORITY_SPEAKER = 1 << 8
P_STREAM = 1 << 9
P_VIEW_CHANNEL = 1 << 10
P_CONNECT = 1 << 20
P_SPEAK = 1 << 21
P_MUTE_MEMBERS = 1 << 22
P_DEAFEN_MEMBERS = 1 << 23
P_MOVE_MEMBERS = 1 << 24
P_USE_VOICE_ACTIVATION = 1 << 25

MEMBER_VOICE_ALLOW = P_VIEW_CHANNEL | P_CONNECT | P_SPEAK | P_STREAM | P_USE_VOICE_ACTIVATION
OWNER_VOICE_ALLOW = (
    MEMBER_VOICE_ALLOW
    | P_MANAGE_CHANNELS
    | P_MOVE_MEMBERS
    | P_MUTE_MEMBERS
    | P_DEAFEN_MEMBERS
    | P_PRIORITY_SPEAKER
)


class RoleCreateError(Exception):
    """Ошибка создания роли с текстом, который можно показать пользователю."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _headers(reason: str | None = None) -> dict:
    settings = get_settings()
    headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
    if reason:
        # Discord ждёт причину в URL-кодировке, кириллицу в заголовок так не положить.
        headers["X-Audit-Log-Reason"] = quote(reason)
    return headers


def _icon_data_uri(data: bytes) -> str:
    kind = _icon_kind(data) or "image/png"
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"


async def _refund(user_id: int) -> None:
    try:
        await add_points(user_id, ROLE_CREATE_COST, reason="role_create_refund")
    except Exception:
        logger.exception("Не удалось вернуть средства за роль пользователю %s", user_id)


def _control_message_payload(name: str, color: int, role_id: int, user_id: int) -> dict:
    """Embed + кнопки управления, как их постит бот при создании роли.

    Кнопки те же (custom_id), что и в RoleControlView — постоянные вьюхи бота
    подхватывают их и на сообщении, отправленном через REST.
    """
    embed = {
        "title": f"Роль {name}",
        "description": (
            f"Владелец: <@{user_id}>\n"
            f"Цвет: `#{color:06X}`\n"
            f"ID роли: `{role_id}`\n\n"
            "Кнопки ниже — только для владельца."
        ),
        "color": color or 0x5865F2,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    components = [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 4,
                    "label": "Удалить роль",
                    "emoji": {"name": "🗑"},
                    "custom_id": CONTROL_DELETE_ID,
                },
                {
                    "type": 2,
                    "style": 2,
                    "label": "Изменить роль",
                    "emoji": {"name": "✏"},
                    "custom_id": CONTROL_EDIT_ID,
                },
                {
                    "type": 2,
                    "style": 3,
                    "label": "Выдать роль",
                    "emoji": {"name": "➕"},
                    "custom_id": CONTROL_GIVE_ID,
                },
            ],
        }
    ]
    return {"embeds": [embed], "components": components}


async def create_custom_role(
    user_id: int,
    username: str,
    name: str,
    color: int,
    icon: bytes,
) -> dict:
    """Создаёт кастомную роль через Discord API и повторяет шаги бота.

    Списывает ROLE_CREATE_COST, создаёт роль с иконкой, войс-канал, приватный
    тред управления, пишет custom_roles и role_grants. При сбое после списания
    средства возвращаются.
    """
    settings = get_settings()
    if not settings.discord_bot_token:
        raise RoleCreateError("Создание ролей через сайт недоступно: не настроен токен бота.")
    guild_id = settings.guild_id

    name = (name or "").strip()
    if not name:
        raise RoleCreateError("Название роли не может быть пустым.")
    if len(name) > 100:
        raise RoleCreateError("Название роли длиннее 100 символов.")
    if not 0 <= color <= 0xFFFFFF:
        raise RoleCreateError("Цвет должен быть hex, например #FF00AA.")

    icon, icon_error = _validate_icon(icon, None)
    if icon_error:
        raise RoleCreateError(icon_error)

    async with AsyncSessionLocal() as db:
        db_user = (
            await db.execute(select(User).where(User.discord_id == user_id))
        ).scalar_one_or_none()
        if db_user is None:
            db.add(User(discord_id=user_id, username=username or str(user_id)))
            await db.commit()
        role_count = (
            await db.execute(
                select(func.count()).select_from(CustomRole).where(
                    CustomRole.owner_discord_id == user_id
                )
            )
        ).scalar_one()
    if role_count >= MAX_ROLES_PER_USER:
        raise RoleCreateError(f"Лимит — {MAX_ROLES_PER_USER} ролей на пользователя.")

    display = await currency_display()
    balance = await get_balance(user_id)
    if balance < ROLE_CREATE_COST:
        raise RoleCreateError(
            f"Недостаточно: нужно {ROLE_CREATE_COST} {display}, у тебя {balance} {display}."
        )

    async with httpx.AsyncClient(timeout=20) as client:
        member_resp = await client.get(
            f"{DISCORD_API}/guilds/{guild_id}/members/{user_id}",
            headers=_headers(),
        )
        if member_resp.status_code == 404:
            raise RoleCreateError("Ты не состоишь на сервере Убежища.")
        if member_resp.status_code != 200:
            logger.error(
                "Discord member lookup failed: %s %s",
                member_resp.status_code,
                member_resp.text[:300],
            )
            raise RoleCreateError("Не удалось проверить участие на сервере. Попробуй позже.")

        try:
            await spend_points(
                user_id,
                ROLE_CREATE_COST,
                reason="role_create",
                source_type="role",
                source_id=None,
            )
        except InsufficientPoints:
            balance = await get_balance(user_id)
            raise RoleCreateError(
                f"Недостаточно: нужно {ROLE_CREATE_COST} {display}, у тебя {balance} {display}."
            )

        role_resp = await client.post(
            f"{DISCORD_API}/guilds/{guild_id}/roles",
            headers=_headers(f"Custom role by {username} ({user_id})"),
            json={
                "name": name,
                "permissions": "0",
                "colors": {"primary_color": color},
                "hoist": False,
                "mentionable": False,
                "icon": _icon_data_uri(icon),
            },
        )
        if role_resp.status_code not in (200, 201):
            logger.error(
                "Discord create role failed: %s %s",
                role_resp.status_code,
                role_resp.text[:300],
            )
            await _refund(user_id)
            raise RoleCreateError(
                "Не удалось создать роль в Discord (проверь права бота и уровень буста сервера). "
                "Средства возвращены."
            )
        role_id = int(role_resp.json()["id"])

        worn = False
        add_resp = await client.put(
            f"{DISCORD_API}/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
            headers=_headers("Custom role create"),
        )
        if add_resp.status_code in (200, 204):
            worn = True
        else:
            logger.warning(
                "Не удалось выдать роль %s пользователю %s: %s %s",
                role_id, user_id, add_resp.status_code, add_resp.text[:200],
            )

        voice_channel_id = None
        voice_resp = await client.post(
            f"{DISCORD_API}/guilds/{guild_id}/channels",
            headers=_headers(f"Custom role voice for {name}"),
            json={
                "name": name[:100],
                "type": 2,
                "parent_id": str(ROLE_VOICE_CATEGORY_ID),
                "permission_overwrites": [
                    {
                        "id": str(guild_id),
                        "type": 0,
                        "allow": "0",
                        "deny": str(P_VIEW_CHANNEL | P_CONNECT),
                    },
                    {
                        "id": str(role_id),
                        "type": 0,
                        "allow": str(MEMBER_VOICE_ALLOW),
                        "deny": "0",
                    },
                    {
                        "id": str(user_id),
                        "type": 1,
                        "allow": str(OWNER_VOICE_ALLOW),
                        "deny": "0",
                    },
                ],
            },
        )
        if voice_resp.status_code in (200, 201):
            voice_channel_id = int(voice_resp.json()["id"])
        else:
            logger.warning(
                "Не удалось создать войс-канал для роли %s: %s %s",
                role_id, voice_resp.status_code, voice_resp.text[:200],
            )

        control_thread_id = 0
        thread_resp = await client.post(
            f"{DISCORD_API}/channels/{ROLE_CHANNEL_ID}/threads",
            headers=_headers(f"Custom role control: {name}"),
            json={"name": name[:100], "type": 12, "invitable": True},
        )
        if thread_resp.status_code in (200, 201):
            control_thread_id = int(thread_resp.json()["id"])
            add_user_resp = await client.put(
                f"{DISCORD_API}/channels/{control_thread_id}/thread-members/{user_id}",
                headers=_headers(),
            )
            if add_user_resp.status_code not in (200, 204):
                logger.warning(
                    "Не удалось добавить владельца в тред %s: %s %s",
                    control_thread_id, add_user_resp.status_code, add_user_resp.text[:200],
                )
            message_resp = await client.post(
                f"{DISCORD_API}/channels/{control_thread_id}/messages",
                headers=_headers(),
                json=_control_message_payload(name, color, role_id, user_id),
            )
            if message_resp.status_code not in (200, 201):
                logger.warning(
                    "Не удалось отправить embed управления в тред %s: %s %s",
                    control_thread_id, message_resp.status_code, message_resp.text[:200],
                )
        else:
            logger.warning(
                "Не удалось создать тред управления для роли %s: %s %s",
                role_id, thread_resp.status_code, thread_resp.text[:200],
            )

    now = _now()
    async with AsyncSessionLocal() as db:
        db.add(CustomRole(
            owner_discord_id=user_id,
            role_id=role_id,
            control_thread_id=control_thread_id,
            voice_channel_id=voice_channel_id,
            name=name,
            color=color,
        ))
        grant = (
            await db.execute(
                select(RoleGrant).where(
                    RoleGrant.role_id == role_id,
                    RoleGrant.user_discord_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if grant is None:
            db.add(RoleGrant(
                role_id=role_id,
                user_discord_id=user_id,
                granted_by=user_id,
                worn=worn,
                granted_at=now,
                worn_at=now if worn else None,
            ))
        else:
            grant.worn = worn
            if worn:
                grant.worn_at = now
        await db.commit()

    return {
        "role": {
            "role_id": role_id,
            "name": name,
            "color": f"#{color:06X}",
            "voice_channel_id": voice_channel_id,
            "control_thread_id": control_thread_id or None,
            "created_at": now.isoformat(),
        },
        "worn": worn,
        "balance": await get_balance(user_id),
    }
