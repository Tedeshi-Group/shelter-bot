from __future__ import annotations

import base64
import logging
import subprocess
import sys
from datetime import datetime, timezone

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select

from backend import greetings
from backend.auth import require_admin, require_user, router as auth_router
from backend.formatting import (
    currency_payload,
    duration_human,
    duration_words,
    human_day,
    human_reason,
    season_glyph,
    season_title,
)
from backend.role_create import RoleCreateError, create_custom_role
from backend.session import COOKIE_NAME, load_session
from backend.settings import get_settings
from cogs.economy import (
    CURRENCY_EMOJI_KEY,
    DAILY_PUBLIC_KEY,
    _season_balance,
    add_points,
    currency_display,
    current_season,
    daily_notifications_open,
    get_setting,
    set_points,
    set_setting,
)
from cogs.roles import MAX_ROLES_PER_USER, _parse_color
from config import DAILY_EVENT_POOL, DAILY_REWARD, ROLE_CREATE_COST
from database import AsyncSessionLocal, engine
from models import (
    CustomRole,
    DailyChallenge,
    PointTransaction,
    RoleGrant,
    User,
    VoiceSession,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="Shelter API", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.include_router(auth_router)


@app.on_event("startup")
async def _startup() -> None:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0:
            logging.info("Alembic migrations applied on API startup")
        else:
            logging.error("Alembic migration failed: %s", result.stderr)
    except Exception:
        logging.exception("Failed to run migrations on API startup")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            conn.exec_driver_sql("PRAGMA busy_timeout=5000")
    except Exception:
        logger.exception("Failed to enable SQLite WAL")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/api/public/info")
async def public_info() -> dict:
    settings = get_settings()
    season, currency = current_season()
    display = await currency_display(currency)
    return {
        "season_key": season,
        "season_label": season_title(season),
        "season_glyph": season_glyph(season),
        "currency": currency_payload(display),
        "discord_invite": settings.discord_invite,
        "guild_id": settings.guild_id,
    }


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc_day() -> str:
    return _utc_now().strftime("%Y-%m-%d")


# --- User cabinet -----------------------------------------------------------


@app.get("/api/me/overview")
async def me_overview(user: dict = Depends(require_user)) -> dict:
    uid = int(user["id"])
    season, currency = current_season()
    display = await currency_display(currency)
    day = _utc_day()
    now = _utc_now()
    month_start = datetime(now.year, now.month, 1)
    day_start = datetime(now.year, now.month, now.day)

    async with AsyncSessionLocal() as db:
        db_user = (
            await db.execute(select(User).where(User.discord_id == uid))
        ).scalar_one_or_none()
        if db_user is None:
            db_user = User(discord_id=uid, username=user.get("username") or str(uid))
            db.add(db_user)
            await db.commit()

        balance = await _season_balance(db, uid, season)

        daily = (
            await db.execute(
                select(DailyChallenge).where(
                    DailyChallenge.user_discord_id == uid,
                    DailyChallenge.day == day,
                )
            )
        ).scalar_one_or_none()

        total_voice = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.user_discord_id == uid)
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()
        month_voice = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.user_discord_id == uid)
                .where(VoiceSession.joined_at >= month_start)
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()
        today_voice = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.user_discord_id == uid)
                .where(VoiceSession.joined_at >= day_start)
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()

        owned_roles = (
            await db.execute(
                select(CustomRole)
                .where(CustomRole.owner_discord_id == uid)
                .order_by(CustomRole.created_at.desc())
            )
        ).scalars().all()
        grants = (
            await db.execute(
                select(RoleGrant, CustomRole, User.username)
                .join(CustomRole, CustomRole.role_id == RoleGrant.role_id)
                .outerjoin(User, User.discord_id == RoleGrant.granted_by)
                .where(RoleGrant.user_discord_id == uid)
                .order_by(RoleGrant.granted_at.desc())
            )
        ).all()

        recent = (
            await db.execute(
                select(PointTransaction)
                .where(PointTransaction.user_discord_id == uid)
                .order_by(PointTransaction.created_at.desc())
                .limit(15)
            )
        ).scalars().all()

        transaction_items = await _transaction_items(db, recent)

    daily_payload = None
    if daily is not None:
        daily_payload = {
            "day": daily.day,
            "day_label": human_day(daily.day),
            "claimed": daily.claimed,
            "reward": DAILY_REWARD,
            "tasks": [
                {
                    "type": daily.event_type_1,
                    "label": DAILY_EVENT_POOL.get(daily.event_type_1, daily.event_type_1),
                    "done": daily.done_1,
                },
                {
                    "type": daily.event_type_2,
                    "label": DAILY_EVENT_POOL.get(daily.event_type_2, daily.event_type_2),
                    "done": daily.done_2,
                },
            ],
        }

    role_items = _role_items(owned_roles, grants)

    return {
        "user": {
            **user,
            "points_cache": db_user.points,
            "created_at": db_user.created_at.isoformat() if db_user else None,
            "total_messages": db_user.total_messages if db_user else 0,
        },
        "season": {
            "key": season,
            "label": season_title(season),
            "glyph": season_glyph(season),
            "currency": currency_payload(display),
            "balance": balance,
        },
        "daily": {
            "open": await daily_notifications_open(),
            "today": daily_payload,
        },
        "voice": {
            "total_seconds": int(total_voice),
            "total_human": duration_human(total_voice),
            "month_seconds": int(month_voice),
            "month_human": duration_human(month_voice),
            "today_seconds": int(today_voice),
            "today_human": duration_human(today_voice),
        },
        "roles": {
            "items": role_items,
            "create": {
                "cost": ROLE_CREATE_COST,
                "limit": MAX_ROLES_PER_USER,
                "used": len(owned_roles),
                "can": len(owned_roles) < MAX_ROLES_PER_USER and balance >= ROLE_CREATE_COST,
            },
        },
        "transactions": transaction_items,
    }


async def _transaction_items(db, rows) -> list[dict]:
    """Транзакции с человекочитаемым заголовком и деталями (длительность войса, день дейлика)."""
    voice_ids = [
        t.source_id for t in rows
        if t.source_type == "voice_session" and t.source_id is not None
    ]
    daily_ids = [
        t.source_id for t in rows
        if t.source_type == "daily_challenge" and t.source_id is not None
    ]

    durations: dict[int, int] = {}
    if voice_ids:
        result = await db.execute(
            select(VoiceSession.id, VoiceSession.duration_seconds)
            .where(VoiceSession.id.in_(voice_ids))
        )
        durations = {row[0]: row[1] for row in result.all() if row[1] is not None}

    days: dict[int, str] = {}
    if daily_ids:
        result = await db.execute(
            select(DailyChallenge.id, DailyChallenge.day).where(DailyChallenge.id.in_(daily_ids))
        )
        days = {row[0]: row[1] for row in result.all()}

    items = []
    for t in rows:
        title, kind = human_reason(t.reason, t.source_type)
        detail = None
        if t.source_type == "voice_session" and t.source_id in durations:
            detail = duration_words(durations[t.source_id])
        elif t.source_type == "daily_challenge" and t.source_id in days:
            day_label = human_day(days[t.source_id])
            detail = f"дейлик за {day_label}" if day_label else None
        items.append({
            "id": t.id,
            "amount": t.amount,
            "title": title,
            "detail": detail,
            "kind": kind,
            "season": t.season,
            "season_label": season_title(t.season),
            "created_at": t.created_at.isoformat(),
        })
    return items


def _role_items(owned_roles, grants) -> list[dict]:
    """Одна карточка на роль: своя роль и выданная одна и та же роль не дублируются."""
    owned_ids = {role.role_id for role in owned_roles}
    grants_by_role_id = {role.role_id: grant for grant, role, _username in grants}

    items = []
    for role in owned_roles:
        grant = grants_by_role_id.get(role.role_id)
        items.append({
            "role_id": role.role_id,
            "name": role.name,
            "color": f"#{role.color:06X}",
            "is_owner": True,
            "worn": bool(grant.worn) if grant is not None else False,
            "created_at": role.created_at.isoformat(),
            "granted_at": grant.granted_at.isoformat() if grant is not None else None,
            "granted_by_name": None,
            "voice_channel_id": role.voice_channel_id,
        })

    for grant, role, granter_username in grants:
        if role.role_id in owned_ids:
            continue
        items.append({
            "role_id": role.role_id,
            "name": role.name,
            "color": f"#{role.color:06X}",
            "is_owner": False,
            "worn": bool(grant.worn),
            "created_at": role.created_at.isoformat(),
            "granted_at": grant.granted_at.isoformat(),
            "granted_by_name": granter_username,
            "voice_channel_id": role.voice_channel_id,
        })
    return items


@app.get("/api/me/transactions")
async def me_transactions(
    user: dict = Depends(require_user),
    limit: int = Query(30, ge=1, le=100),
) -> dict:
    uid = int(user["id"])
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(PointTransaction)
                .where(PointTransaction.user_discord_id == uid)
                .order_by(PointTransaction.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        items = await _transaction_items(db, rows)
    return {"items": items}


class RoleCreateBody(BaseModel):
    name: str = Field(..., max_length=100)
    color: str = Field(..., max_length=7, description="Цвет в hex, например #FF00AA")
    icon_base64: str = Field(..., description="Иконка роли в base64 (PNG/JPG/WebP/GIF)")


@app.post("/api/me/roles")
async def me_create_role(body: RoleCreateBody, user: dict = Depends(require_user)) -> dict:
    """Создаёт кастомную роль: списывает стоимость и создаёт роль в Discord."""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Название роли не может быть пустым.")

    color = _parse_color(body.color or "")
    if color is None:
        raise HTTPException(status_code=400, detail="Цвет должен быть hex, например #FF00AA.")

    if len(body.icon_base64) > 400_000:
        raise HTTPException(status_code=400, detail="Иконка больше 256KB.")
    try:
        icon = base64.b64decode(body.icon_base64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Не удалось прочитать иконку роли.")

    try:
        result = await create_custom_role(
            int(user["id"]),
            user.get("username") or str(user["id"]),
            name,
            color,
            icon,
        )
    except RoleCreateError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, **result}


# --- Тайные поздравления ----------------------------------------------------


class GreetingBody(BaseModel):
    recipient_id: int = Field(..., description="Discord ID получателя")
    tz: str = Field(..., max_length=64, description="Часовой пояс получателя")
    body: str = Field(..., max_length=2000)
    anonymous: bool = False


@app.get("/api/members")
async def member_list(user: dict = Depends(require_user)) -> dict:
    """Участники сервера для выбора получателя поздравления."""
    items = await greetings.guild_members()
    uid = int(user["id"])
    return {"items": [m for m in items if m["id"] != uid]}


@app.get("/api/me/greetings")
async def me_greetings(user: dict = Depends(require_user)) -> dict:
    uid = int(user["id"])
    rows = await greetings.my_greetings(uid)
    members = await greetings.guild_members()
    return {
        "count": len(rows),
        "deliver_at": greetings.deliver_at_iso(),
        "items": greetings.greeting_items(rows, members),
    }


@app.post("/api/me/greetings")
async def me_create_greeting(body: GreetingBody, user: dict = Depends(require_user)) -> dict:
    try:
        row = await greetings.create_greeting(
            int(user["id"]),
            int(body.recipient_id),
            body.tz,
            body.body,
            bool(body.anonymous),
        )
    except greetings.GreetingError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "id": row.id, "deliver_at": row.deliver_at.isoformat() + "Z"}


# --- Admin ------------------------------------------------------------------


@app.get("/api/admin/overview")
async def admin_overview(_: dict = Depends(require_admin)) -> dict:
    season, currency = current_season()
    display = await currency_display(currency)
    settings = get_settings()
    now = _utc_now()
    month_start = datetime(now.year, now.month, 1)

    async with AsyncSessionLocal() as db:
        users_count = (await db.execute(select(func.count(User.discord_id)))).scalar_one()
        roles_count = (await db.execute(select(func.count(CustomRole.id)))).scalar_one()
        voice_total = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()
        voice_month = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.joined_at >= month_start)
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()
        season_issued = (
            await db.execute(
                select(func.coalesce(func.sum(PointTransaction.amount), 0))
                .where(PointTransaction.season == season)
            )
        ).scalar_one()

    return {
        "season": {
            "key": season,
            "label": season_title(season),
            "glyph": season_glyph(season),
            "currency": currency_payload(display),
        },
        "stats": {
            "users": int(users_count),
            "custom_roles": int(roles_count),
            "voice_total_seconds": int(voice_total),
            "voice_total_human": duration_human(voice_total),
            "voice_month_seconds": int(voice_month),
            "voice_month_human": duration_human(voice_month),
            "season_issued": int(season_issued),
        },
        "settings": {
            "currency_emoji": await get_setting(CURRENCY_EMOJI_KEY),
            "daily_public": await daily_notifications_open(),
            "daily_public_flag": await get_setting(DAILY_PUBLIC_KEY) == "1",
            "discord_invite": settings.discord_invite,
            "guild_id": settings.guild_id,
        },
    }


@app.get("/api/admin/users")
async def admin_users(
    _: dict = Depends(require_admin),
    q: str | None = Query(default=None),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    season, _currency = current_season()
    async with AsyncSessionLocal() as db:
        balance_sq = (
            select(
                PointTransaction.user_discord_id.label("uid"),
                func.coalesce(func.sum(PointTransaction.amount), 0).label("balance"),
            )
            .where(PointTransaction.season == season)
            .group_by(PointTransaction.user_discord_id)
            .subquery()
        )
        stmt = (
            select(User, func.coalesce(balance_sq.c.balance, 0))
            .outerjoin(balance_sq, balance_sq.c.uid == User.discord_id)
            .order_by(desc(func.coalesce(balance_sq.c.balance, 0)), User.username)
            .limit(limit)
        )
        if q:
            like = f"%{q.strip()}%"
            conditions = [User.username.ilike(like)]
            if q.strip().isdigit():
                conditions.append(User.discord_id == int(q.strip()))
            stmt = stmt.where(or_(*conditions))
        rows = (await db.execute(stmt)).all()

    return {
        "season": season,
        "items": [
            {
                "discord_id": u.discord_id,
                "username": u.username,
                "total_messages": u.total_messages,
                "created_at": u.created_at.isoformat(),
                "balance": int(balance),
            }
            for u, balance in rows
        ],
    }


class PointsBody(BaseModel):
    amount: int = Field(..., description="Дельта баллов (можно отрицательную)")
    reason: str = Field("admin_web", max_length=64)


class SetPointsBody(BaseModel):
    amount: int = Field(..., ge=0)
    reason: str = Field("admin_web_set", max_length=64)


async def _ensure_user(uid: int, username: str | None = None) -> None:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.discord_id == uid))).scalar_one_or_none()
        if user is None:
            db.add(User(discord_id=uid, username=username or str(uid)))
            await db.commit()


@app.post("/api/admin/users/{user_id}/points")
async def admin_add_points(
    user_id: int,
    body: PointsBody,
    admin: dict = Depends(require_admin),
) -> dict:
    await _ensure_user(user_id)
    balance = await add_points(
        user_id,
        body.amount,
        body.reason or "admin_web",
        source_type="admin_web",
        source_id=int(datetime.now(timezone.utc).timestamp() * 1000),
    )
    return {"ok": True, "balance": balance, "by": admin["username"]}


@app.post("/api/admin/users/{user_id}/points/set")
async def admin_set_points(
    user_id: int,
    body: SetPointsBody,
    admin: dict = Depends(require_admin),
) -> dict:
    await _ensure_user(user_id)
    balance = await set_points(user_id, body.amount, body.reason or "admin_web_set")
    return {"ok": True, "balance": balance, "by": admin["username"]}


@app.get("/api/admin/users/{user_id}")
async def admin_user_detail(user_id: int, _: dict = Depends(require_admin)) -> dict:
    season, _currency = current_season()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.discord_id == user_id))).scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        balance = await _season_balance(db, user_id, season)
        txs = (
            await db.execute(
                select(PointTransaction)
                .where(PointTransaction.user_discord_id == user_id)
                .order_by(PointTransaction.created_at.desc())
                .limit(30)
            )
        ).scalars().all()
        voice = (
            await db.execute(
                select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
                .where(VoiceSession.user_discord_id == user_id)
                .where(VoiceSession.duration_seconds.isnot(None))
            )
        ).scalar_one()
        roles = (
            await db.execute(select(CustomRole).where(CustomRole.owner_discord_id == user_id))
        ).scalars().all()
    return {
        "user": {
            "discord_id": user.discord_id,
            "username": user.username,
            "total_messages": user.total_messages,
            "created_at": user.created_at.isoformat(),
            "balance": balance,
            "voice_total_seconds": int(voice),
            "voice_total_human": duration_human(voice),
        },
        "transactions": [
            {
                "id": t.id,
                "amount": t.amount,
                "reason": t.reason,
                "season": t.season,
                "created_at": t.created_at.isoformat(),
            }
            for t in txs
        ],
        "roles": [
            {
                "role_id": r.role_id,
                "name": r.name,
                "color": f"#{r.color:06X}",
                "control_thread_id": r.control_thread_id,
                "voice_channel_id": r.voice_channel_id,
                "created_at": r.created_at.isoformat(),
            }
            for r in roles
        ],
    }


@app.get("/api/admin/roles")
async def admin_roles(_: dict = Depends(require_admin)) -> dict:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(CustomRole, User.username)
                .outerjoin(User, User.discord_id == CustomRole.owner_discord_id)
                .order_by(CustomRole.created_at.desc())
            )
        ).all()
    return {
        "items": [
            {
                "id": role.id,
                "role_id": role.role_id,
                "name": role.name,
                "color": f"#{role.color:06X}",
                "owner_discord_id": role.owner_discord_id,
                "owner_username": username,
                "control_thread_id": role.control_thread_id,
                "voice_channel_id": role.voice_channel_id,
                "created_at": role.created_at.isoformat(),
            }
            for role, username in rows
        ]
    }


@app.delete("/api/admin/roles/{role_id}")
async def admin_delete_role(role_id: int, admin: dict = Depends(require_admin)) -> dict:
    settings = get_settings()
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(select(CustomRole).where(CustomRole.role_id == role_id))
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Роль не найдена в БД")
        thread_id = row.control_thread_id
        db_role_id = row.id
        await db.execute(CustomRole.__table__.delete().where(CustomRole.id == db_role_id))
        await db.commit()

    discord_deleted = False
    discord_error = None
    if settings.discord_bot_token:
        headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.delete(
                f"https://discord.com/api/v10/guilds/{settings.guild_id}/roles/{role_id}",
                headers=headers,
            )
            discord_deleted = resp.status_code in (200, 204, 404)
            if resp.status_code not in (200, 204, 404):
                discord_error = resp.text[:200]
            if thread_id:
                await client.delete(
                    f"https://discord.com/api/v10/channels/{thread_id}",
                    headers=headers,
                )

    return {
        "ok": True,
        "discord_deleted": discord_deleted,
        "discord_error": discord_error,
        "by": admin["username"],
    }


class SettingsBody(BaseModel):
    currency_emoji: str | None = Field(default=None, max_length=255)
    clear_currency_emoji: bool = False
    daily_public: bool | None = None


@app.put("/api/admin/settings")
async def admin_settings(body: SettingsBody, admin: dict = Depends(require_admin)) -> dict:
    if body.clear_currency_emoji:
        await set_setting(CURRENCY_EMOJI_KEY, None)
    elif body.currency_emoji is not None:
        raw = body.currency_emoji.strip()
        if raw:
            await set_setting(CURRENCY_EMOJI_KEY, raw[:255])
        else:
            await set_setting(CURRENCY_EMOJI_KEY, None)

    if body.daily_public is True:
        await set_setting(DAILY_PUBLIC_KEY, "1")
    elif body.daily_public is False:
        await set_setting(DAILY_PUBLIC_KEY, None)

    return {
        "ok": True,
        "currency_emoji": await get_setting(CURRENCY_EMOJI_KEY),
        "daily_public_flag": await get_setting(DAILY_PUBLIC_KEY) == "1",
        "daily_public": await daily_notifications_open(),
        "by": admin["username"],
    }


@app.exception_handler(StarletteHTTPException)
async def http_exception(request: Request, exc: StarletteHTTPException):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка"})


def get_session_from_request(request: Request) -> dict | None:
    return load_session(request.cookies.get(COOKIE_NAME))
