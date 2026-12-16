"""Secret pre-New-Year unfreeze easter egg.

Regular users (not admin / not early role) who run New Year commands
before New Year get freeze-thaw phrases. After enough attempts there is
a 20% chance to 'unfreeze' — recorded in unfreeze_progress for later rewards.
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timezone

from sqlalchemy import select

from cogs.economy import daily_allowed
from database import AsyncSessionLocal
from models import UnfreezeProgress

logger = logging.getLogger(__name__)

MSG_FIRST = (
    "Ой-йо, мне кажется ты нашёл что-то древнее и замороженное. "
    "Нужно постараться разморозить потаённое. Пропиши команду ещё раз, не стесняйся"
)

MSG_WARMING = [
    "Становится теплее, поднажми!",
    "Лёд трещит, продолжай!",
    "Почти у цели, ещё разок!",
    "Потаённое слабеет, не сдавайся!",
    "Теплее, теплее... ещё раз!",
    "Замёрзшее сопротивляется, но тает!",
    "Хороший ритм! Пропиши команду снова.",
    "Чуешь? Уже не такая стужа.",
]

MSG_SUCCESS = (
    "МОЛОДЕЦ, твоя часть разморожена. "
    "Теперь нужно бы подозвать друзей, проси их тоже разморозить сервер!"
)

MSG_ALREADY = (
    "Ты уже разморозил свою часть, проси друзей прописать команду, "
    "чтобы быстрее разморозить функционал"
)

UNFREEZE_MIN_ATTEMPTS = 5
UNFREEZE_CHANCE = 0.20


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _get_progress(db, user_discord_id: int) -> UnfreezeProgress:
    row = (
        await db.execute(
            select(UnfreezeProgress).where(
                UnfreezeProgress.user_discord_id == user_discord_id
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        return row
    row = UnfreezeProgress(user_discord_id=user_discord_id, attempts=0, unfrozen=False)
    db.add(row)
    await db.flush()
    return row


async def ny_command_gate(user_discord_id: int) -> str | None:
    """Return an easter-egg message to show instead of the command, or None to proceed.

    Applies only before New Year to users who are not admin and not early-role.
    """
    if await daily_allowed(user_discord_id):
        return None

    async with AsyncSessionLocal() as db:
        row = await _get_progress(db, user_discord_id)

        if row.unfrozen:
            await db.commit()
            return MSG_ALREADY

        row.attempts = (row.attempts or 0) + 1
        attempts = row.attempts

        unfreeze = (
            attempts >= UNFREEZE_MIN_ATTEMPTS
            and random.random() < UNFREEZE_CHANCE
        )
        if unfreeze:
            row.unfrozen = True
            row.unfrozen_at = _utc_now()
            await db.commit()
            logger.info(
                "Secret unfreeze achieved by %s after %s attempts",
                user_discord_id,
                attempts,
            )
            try:
                from cogs.teaser import note_secret

                await note_secret(user_discord_id, "unfreeze")
            except Exception:
                logger.exception("failed to record teaser secret for unfreeze")
            return MSG_SUCCESS

        await db.commit()

    if attempts <= 1:
        return MSG_FIRST
    return random.choice(MSG_WARMING)
