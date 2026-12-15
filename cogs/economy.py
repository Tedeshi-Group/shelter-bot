from __future__ import annotations

import logging
import random
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from config import DAILY_EVENT_POOL, DAILY_REWARD, POINTS_PER_MESSAGE, POINTS_PER_VOICE_MINUTE
from database import AsyncSessionLocal
from models import DailyChallenge, PointTransaction, User, VoiceSession

logger = logging.getLogger(__name__)


class InsufficientPoints(Exception):
    """Not enough points to complete a spend."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc_day(now: datetime | None = None) -> str:
    return (now or _utc_now()).strftime("%Y-%m-%d")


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


async def _add_points_in_session(
    db,
    user_discord_id: int,
    amount: int,
    reason: str,
    *,
    source_type: str | None = None,
    source_id: int | None = None,
) -> int:
    """Insert a point transaction and update users.points. Returns new balance.

    Idempotent when (source_type, source_id) is provided: a second call is a no-op.
    Caller owns the transaction (commit/rollback).
    """
    if amount == 0:
        user = await _get_or_create_user(db, user_discord_id)
        return user.points or 0

    if await _has_source(db, source_type, source_id):
        user = await _get_or_create_user(db, user_discord_id)
        return user.points or 0

    user = await _get_or_create_user(db, user_discord_id)
    user.points = (user.points or 0) + amount
    db.add(PointTransaction(
        user_discord_id=user_discord_id,
        amount=amount,
        reason=reason,
        source_type=source_type,
        source_id=source_id,
    ))
    return user.points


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
    """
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
    async with AsyncSessionLocal() as db:
        user = (await db.execute(
            select(User).where(User.discord_id == user_discord_id)
        )).scalar_one_or_none()
        return (user.points or 0) if user else 0


async def add_points(
    user_discord_id: int,
    amount: int,
    reason: str,
    *,
    source_type: str | None = None,
    source_id: int | None = None,
) -> int:
    """Add points (amount may be negative). Returns the new balance.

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
    """Spend points (amount > 0). Returns the new balance.

    Raises InsufficientPoints when balance is too low (nothing is written).
    Idempotent when source_type+source_id is given.
    """
    if amount < 0:
        raise ValueError("spend_points expects a positive amount")
    if amount == 0:
        return await get_balance(user_discord_id)

    async with AsyncSessionLocal() as db:
        user = await _get_or_create_user(db, user_discord_id)
        if await _has_source(db, source_type, source_id):
            return user.points or 0
        if (user.points or 0) < amount:
            raise InsufficientPoints(
                f"user {user_discord_id} has {user.points or 0}, needs {amount}"
            )
        balance = await _add_points_in_session(
            db, user_discord_id, -amount, reason,
            source_type=source_type, source_id=source_id,
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return await get_balance(user_discord_id)
        return balance


async def set_points(
    user_discord_id: int,
    amount: int,
    reason: str = "admin_set",
) -> int:
    """Set absolute balance. Records a ledger row with the delta. Returns new balance."""
    async with AsyncSessionLocal() as db:
        user = await _get_or_create_user(db, user_discord_id)
        delta = amount - (user.points or 0)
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
        return "Дейлик на сегодня ещё не выпал (напиши сообщение или зайди в войс)."
    labels = []
    for event_type, done in ((ch.event_type_1, ch.done_1), (ch.event_type_2, ch.done_2)):
        mark = "✅" if done else "⬜"
        labels.append(f"{mark} {DAILY_EVENT_POOL.get(event_type, event_type)}")
    status = "выдан" if ch.claimed else ("готов! 🎉" if ch.done_1 and ch.done_2 else "в процессе")
    return f"Дейлик ({status}): " + " | ".join(labels)


class Economy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Показать баланс баллов и статус дейлика")
    async def balance(self, interaction: discord.Interaction):
        async with AsyncSessionLocal() as db:
            user = (await db.execute(
                select(User).where(User.discord_id == interaction.user.id)
            )).scalar_one_or_none()
            points = (user.points or 0) if user else 0
            daily = await _daily_status_text(db, interaction.user.id)

        embed = discord.Embed(
            title=f"Баланс — {interaction.user.display_name}",
            color=discord.Color.gold(),
            timestamp=_utc_now().replace(tzinfo=timezone.utc),
        )
        embed.add_field(name="Баллы", value=f"**{points}**", inline=True)
        embed.add_field(name="Дейлик", value=daily, inline=False)
        embed.set_footer(text="Баллы за войс, сообщения и дейлик-лотерею")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="top", description="Лидерборд по баллам")
    @app_commands.describe(limit="Сколько мест показать (по умолчанию 10)")
    async def top(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10):
        async with AsyncSessionLocal() as db:
            results = (await db.execute(
                select(User.discord_id, User.username, User.points)
                .where(User.points > 0)
                .order_by(User.points.desc())
                .limit(limit)
            )).all()

        if not results:
            await interaction.response.send_message("Пока никто не заработал баллов.", ephemeral=True)
            return

        lines = []
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        for i, (discord_id, username, points) in enumerate(results, 1):
            prefix = medals.get(i, f"{i}.")
            member = interaction.guild.get_member(discord_id) if interaction.guild else None
            name = member.display_name if member else username
            lines.append(f"{prefix} **{name}** — {points}")

        embed = discord.Embed(
            title="🏆 Лидерборд по баллам",
            description="\n".join(lines),
            color=discord.Color.blurple(),
            timestamp=_utc_now().replace(tzinfo=timezone.utc),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Economy(bot))
