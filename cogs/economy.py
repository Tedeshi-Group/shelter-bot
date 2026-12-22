from __future__ import annotations

import logging
import os
import random
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from config import (
    DAILY_EARLY_ROLE_ID,
    DAILY_EVENT_POOL,
    DAILY_PUBLIC_START,
    DAILY_REWARD,
    POINTS_PER_MESSAGE,
    POINTS_PER_VOICE_MINUTE,
    SEASON_CURRENCY,
    SEASON_TITLE,
)
from database import AsyncSessionLocal
from models import DailyChallenge, PointTransaction, Setting, User, VoiceSession

logger = logging.getLogger(__name__)

CURRENCY_EMOJI_KEY = "currency_emoji"
DAILY_PUBLIC_KEY = "daily_public_active"

# Bot reference for early-access daily checks (admin / special role).
_bot: commands.Bot | None = None


class InsufficientPoints(Exception):
    """Not enough points to complete a spend."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc_day(now: datetime | None = None) -> str:
    return (now or _utc_now()).strftime("%Y-%m-%d")


def current_season(now: datetime | None = None) -> tuple[str, str]:
    """Return (season_key, currency_name) for a timestamp.

    season_key is "<start_year>-<season>" — winter starts in December
    and rolls into the next year's Jan/Feb under the same key.
    """
    now = now or _utc_now()
    month = now.month
    year = now.year
    if month == 12:
        key = f"{year}-winter"
    elif month in (1, 2):
        key = f"{year - 1}-winter"
    elif month in (3, 4, 5):
        key = f"{year}-spring"
    elif month in (6, 7, 8):
        key = f"{year}-summer"
    else:
        key = f"{year}-autumn"
    return key, SEASON_CURRENCY[key.split("-", 1)[1]]


def season_label(season_key: str | None = None) -> str:
    """Human title like «зима 2026»."""
    key = season_key or current_season()[0]
    year, name = key.split("-", 1)
    return f"{SEASON_TITLE.get(name, name)} {year}"


async def get_setting(key: str) -> str | None:
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
        return row.value if row else None


async def set_setting(key: str, value: str | None) -> None:
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
        if value is None:
            if row is not None:
                await db.delete(row)
        elif row is None:
            db.add(Setting(key=key, value=value[:255]))
        else:
            row.value = value[:255]
        await db.commit()


async def currency_display(currency_name: str | None = None) -> str:
    """Emoji if set, otherwise the seasonal currency name (снежки/…)."""
    emoji = await get_setting(CURRENCY_EMOJI_KEY)
    if emoji:
        return emoji
    return currency_name or current_season()[1]


def fmt_amount(amount: int, display: str) -> str:
    """Format a number with the currency unit/emoji next to it: 1200 ❄."""
    return f"{amount} {display}"


async def daily_notifications_open(now: datetime | None = None) -> bool:
    """Public daily UI / notifications start after New Year, or when release flips the flag."""
    if (now or _utc_now()) >= DAILY_PUBLIC_START:
        return True
    return await get_setting(DAILY_PUBLIC_KEY) == "1"


async def daily_allowed(user_discord_id: int) -> bool:
    """Who may progress/claim dailies.

    After New Year (or release flag) — everyone. Before — only admins and DAILY_EARLY_ROLE_ID.
    """
    if await daily_notifications_open():
        return True
    if _bot is None:
        return False
    guild = _bot.get_guild(int(os.getenv("GUILD_ID", "1307622842048839731")))
    if guild is None:
        return False
    member = guild.get_member(user_discord_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_discord_id)
        except Exception:
            return False
    if member.guild_permissions.administrator:
        return True
    return any(role.id == DAILY_EARLY_ROLE_ID for role in member.roles)


async def _get_or_create_user(db, user_discord_id: int) -> User:
    user = (await db.execute(
        select(User).where(User.discord_id == user_discord_id)
    )).scalar_one_or_none()
    if user is not None:
        return user
    user = User(discord_id=user_discord_id, username=str(user_discord_id))
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
    except IntegrityError:
        user = (await db.execute(
            select(User).where(User.discord_id == user_discord_id)
        )).scalar_one()
    return user


async def _has_source(db, source_type: str | None, source_id: int | None) -> bool:
    if not source_type or source_id is None:
        return False
    existing = (await db.execute(
        select(PointTransaction.id).where(
            PointTransaction.source_type == source_type,
            PointTransaction.source_id == source_id,
        )
    )).first()
    return existing is not None


async def _season_balance(
    db,
    user_discord_id: int,
    season: str | None = None,
) -> int:
    season = season or current_season()[0]
    return int((await db.execute(
        select(func.coalesce(func.sum(PointTransaction.amount), 0))
        .where(PointTransaction.user_discord_id == user_discord_id)
        .where(PointTransaction.season == season)
    )).scalar_one())


async def _add_points_in_session(
    db,
    user_discord_id: int,
    amount: int,
    reason: str,
    *,
    source_type: str | None = None,
    source_id: int | None = None,
) -> int:
    """Insert a season-scoped point transaction. Returns new season balance.

    Idempotent when (source_type, source_id) is provided: a second call is a no-op.
    Caller owns the transaction (commit/rollback).
    """
    season, _currency = current_season()

    if amount == 0 or await _has_source(db, source_type, source_id):
        return await _season_balance(db, user_discord_id, season)

    user = await _get_or_create_user(db, user_discord_id)
    db.add(PointTransaction(
        user_discord_id=user_discord_id,
        amount=amount,
        reason=reason,
        season=season,
        source_type=source_type,
        source_id=source_id,
    ))
    await db.flush()
    balance = await _season_balance(db, user_discord_id, season)
    # Keep users.points as a denormalized current-season cache for /top.
    user.points = balance
    return balance


async def _get_or_create_challenge(db, user_discord_id: int) -> DailyChallenge:
    day = _utc_day()
    ch = (await db.execute(
        select(DailyChallenge).where(
            DailyChallenge.user_discord_id == user_discord_id,
            DailyChallenge.day == day,
        )
    )).scalar_one_or_none()
    if ch is not None:
        return ch
    events = random.sample(list(DAILY_EVENT_POOL.keys()), 2)
    ch = DailyChallenge(
        user_discord_id=user_discord_id,
        day=day,
        event_type_1=events[0],
        event_type_2=events[1],
    )
    try:
        async with db.begin_nested():
            db.add(ch)
            await db.flush()
    except IntegrityError:
        ch = (await db.execute(
            select(DailyChallenge).where(
                DailyChallenge.user_discord_id == user_discord_id,
                DailyChallenge.day == day,
            )
        )).scalar_one()
    return ch


async def _progress_daily(db, user_discord_id: int, event_type: str) -> bool:
    """Mark a daily-challenge event done; claim DAILY_REWARD when both are done.

    Returns True if the reward was claimed by this call.
    Silently no-ops when the user is not in the daily allow-list yet.
    """
    if not await daily_allowed(user_discord_id):
        return False

    ch = await _get_or_create_challenge(db, user_discord_id)
    changed = False
    if ch.event_type_1 == event_type and not ch.done_1:
        ch.done_1 = True
        changed = True
    if ch.event_type_2 == event_type and not ch.done_2:
        ch.done_2 = True
        changed = True
    if changed:
        ch.updated_at = _utc_now()
    if ch.done_1 and ch.done_2 and not ch.claimed:
        ch.claimed = True
        ch.updated_at = _utc_now()
        await _add_points_in_session(
            db, user_discord_id, DAILY_REWARD, "daily",
            source_type="daily_challenge", source_id=ch.id,
        )
        return True
    return False


async def get_balance(user_discord_id: int) -> int:
    """Current-season balance (does not carry over between seasons)."""
    async with AsyncSessionLocal() as db:
        return await _season_balance(db, user_discord_id)


async def add_points(
    user_discord_id: int,
    amount: int,
    reason: str,
    *,
    source_type: str | None = None,
    source_id: int | None = None,
) -> int:
    """Add points to the current season (amount may be negative). Returns the new balance.

    Idempotent when source_type+source_id is given: repeat calls do not double-credit.
    """
    async with AsyncSessionLocal() as db:
        balance = await _add_points_in_session(
            db, user_discord_id, amount, reason,
            source_type=source_type, source_id=source_id,
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return await get_balance(user_discord_id)
        return balance


async def spend_points(
    user_discord_id: int,
    amount: int,
    reason: str,
    *,
    source_type: str | None = None,
    source_id: int | None = None,
) -> int:
    """Spend current-season points (amount > 0). Returns the new balance.

    Raises InsufficientPoints when season balance is too low (nothing is written).
    Idempotent when source_type+source_id is given.
    """
    if amount < 0:
        raise ValueError("spend_points expects a positive amount")
    if amount == 0:
        return await get_balance(user_discord_id)

    async with AsyncSessionLocal() as db:
        season, currency = current_season()
        if await _has_source(db, source_type, source_id):
            return await _season_balance(db, user_discord_id, season)
        balance = await _season_balance(db, user_discord_id, season)
        if balance < amount:
            raise InsufficientPoints(
                f"user {user_discord_id} has {balance} {currency}, needs {amount}"
            )
        new_balance = await _add_points_in_session(
            db, user_discord_id, -amount, reason,
            source_type=source_type, source_id=source_id,
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return await get_balance(user_discord_id)
        return new_balance


async def set_points(
    user_discord_id: int,
    amount: int,
    reason: str = "admin_set",
) -> int:
    """Set absolute current-season balance. Records a ledger row with the delta."""
    async with AsyncSessionLocal() as db:
        season, _currency = current_season()
        current = await _season_balance(db, user_discord_id, season)
        delta = amount - current
        balance = await _add_points_in_session(db, user_discord_id, delta, reason)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return await get_balance(user_discord_id)
        return balance


async def on_voice_session_closed(
    session_id: int,
    user_discord_id: int,
    duration_seconds: int | None,
) -> None:
    """Award voice points for one closed session + progress voice daily events.

    Idempotent per session_id (source_type='voice_session'). Called from
    on_voice_state_update (leave/move) and bot.refresh_sessions.
    """
    if duration_seconds is None or duration_seconds < 0:
        return

    minutes = duration_seconds // 60
    points = minutes * POINTS_PER_VOICE_MINUTE

    async with AsyncSessionLocal() as db:
        if points > 0:
            await _add_points_in_session(
                db, user_discord_id, points, "voice",
                source_type="voice_session", source_id=session_id,
            )

        # Cumulative voice time for today drives the duration challenges.
        day_start = datetime(*map(int, _utc_day().split("-")))
        total_today = (await db.execute(
            select(func.coalesce(func.sum(VoiceSession.duration_seconds), 0))
            .where(VoiceSession.user_discord_id == user_discord_id)
            .where(VoiceSession.joined_at >= day_start)
            .where(VoiceSession.duration_seconds.isnot(None))
        )).scalar_one()

        claimed = False
        if total_today >= 60 * 60:
            claimed = await _progress_daily(db, user_discord_id, "voice_60m") or claimed
        if total_today >= 30 * 60:
            claimed = await _progress_daily(db, user_discord_id, "voice_30m") or claimed
        if total_today >= 10 * 60:
            claimed = await _progress_daily(db, user_discord_id, "voice_10m") or claimed

        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return
        if claimed:
            logger.info("Daily reward claimed by %s (voice)", user_discord_id)


async def on_voice_join(user_discord_id: int) -> None:
    """Progress the daily 'voice_join' challenge (real joins/moves only)."""
    async with AsyncSessionLocal() as db:
        claimed = await _progress_daily(db, user_discord_id, "voice_join")
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return
        if claimed:
            logger.info("Daily reward claimed by %s (voice join)", user_discord_id)


async def on_user_message(user_discord_id: int, message_id: int) -> None:
    """Award message points + progress the daily 'message_send' challenge."""
    async with AsyncSessionLocal() as db:
        if POINTS_PER_MESSAGE:
            await _add_points_in_session(
                db, user_discord_id, POINTS_PER_MESSAGE, "message",
                source_type="message", source_id=message_id,
            )
        claimed = await _progress_daily(db, user_discord_id, "message_send")
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return
        if claimed:
            logger.info("Daily reward claimed by %s (message)", user_discord_id)


async def _daily_status_text(db, user_discord_id: int) -> str:
    day = _utc_day()
    ch = (await db.execute(
        select(DailyChallenge).where(
            DailyChallenge.user_discord_id == user_discord_id,
            DailyChallenge.day == day,
        )
    )).scalar_one_or_none()
    if ch is None:
        return "Дейлик на сегодня ещё не выпал."
    labels = []
    for event_type, done in ((ch.event_type_1, ch.done_1), (ch.event_type_2, ch.done_2)):
        mark = "✅" if done else "⬜"
        labels.append(f"{mark} {DAILY_EVENT_POOL.get(event_type, event_type)}")
    status = "выдан" if ch.claimed else ("готов! 🎉" if ch.done_1 and ch.done_2 else "в процессе")
    return f"Дейлик ({status}): " + " | ".join(labels)


class Economy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Показать баланс за сезон и статус дейлика")
    async def balance(self, interaction: discord.Interaction):
        from cogs.unfreeze import ny_command_gate

        gate = await ny_command_gate(interaction.user.id)
        if gate is not None:
            embed = discord.Embed(
                description=gate,
                color=discord.Color.blue(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        season, currency = current_season()
        async with AsyncSessionLocal() as db:
            points = await _season_balance(db, interaction.user.id, season)
        display = await currency_display(currency)

        embed = discord.Embed(
            title=f"Баланс — {interaction.user.display_name}",
            color=discord.Color.gold(),
            timestamp=_utc_now().replace(tzinfo=timezone.utc),
        )
        embed.add_field(name=season_label(season), value=fmt_amount(points, display), inline=True)
        # Daily notifications are hidden until New Year (soft-launch gate).
        if await daily_notifications_open():
            async with AsyncSessionLocal() as db:
                daily = await _daily_status_text(db, interaction.user.id)
            embed.add_field(name="Дейлик", value=daily, inline=False)
        embed.set_footer(text="Балансы не переносятся между сезонами.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="top", description="Лидерборд по валюте текущего сезона")
    @app_commands.describe(limit="Сколько мест показать (по умолчанию 10)")
    async def top(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10):
        from cogs.unfreeze import ny_command_gate

        gate = await ny_command_gate(interaction.user.id)
        if gate is not None:
            embed = discord.Embed(
                description=gate,
                color=discord.Color.blue(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        season, currency = current_season()
        display = await currency_display(currency)
        async with AsyncSessionLocal() as db:
            results = (await db.execute(
                select(
                    PointTransaction.user_discord_id,
                    User.username,
                    func.coalesce(func.sum(PointTransaction.amount), 0).label("total"),
                )
                .outerjoin(User, User.discord_id == PointTransaction.user_discord_id)
                .where(PointTransaction.season == season)
                .group_by(PointTransaction.user_discord_id, User.username)
                .having(func.sum(PointTransaction.amount) > 0)
                .order_by(func.sum(PointTransaction.amount).desc())
                .limit(limit)
            )).all()

        if not results:
            await interaction.response.send_message(
                f"Пока никто не заработал {display} в этом сезоне.", ephemeral=True
            )
            return

        lines = []
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        for i, (discord_id, username, total) in enumerate(results, 1):
            prefix = medals.get(i, f"{i}.")
            member = interaction.guild.get_member(discord_id) if interaction.guild else None
            name = member.display_name if member else (username or str(discord_id))
            lines.append(f"{prefix} **{name}** — {fmt_amount(total, display)}")

        embed = discord.Embed(
            title=f"🏆 {season_label(season)}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
            timestamp=_utc_now().replace(tzinfo=timezone.utc),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    global _bot
    _bot = bot
    await bot.add_cog(Economy(bot))
