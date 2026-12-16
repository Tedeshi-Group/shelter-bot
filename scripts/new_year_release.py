"""Release the New Year update in one shot.

    python scripts/new_year_release.py --dry-run
    python scripts/new_year_release.py

What it does (production):
  1. Sets bot avatar from New Year GIF.
  2. Opens channel 1582410522777624616 for @everyone (view + history).
  3. Posts the update embed (features, roles, look, stickers, NY greeting,
     winners later at a separate event).
  4. Turns teaser secrets OFF (Setting teaser_secrets_active = 0).

Dry-run: prints actions, only logs, no writes except optional avatar skip.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

import aiohttp
import discord
from dotenv import load_dotenv

# project root on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)-8s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("new_year_release")

GUILD_ID = int(os.getenv("GUILD_ID", "1307622842048839731"))
TEASER_CHANNEL_ID = 1582410522777624616
AVATAR_URL = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/new-year-avatar.gif"
)
TEASER_ACTIVE_KEY = "teaser_secrets_active"

# Role mentions in the announcement (customize if needed).
ANNOUNCE_COLOR = 0x88C8FF


async def fetch_bytes(url: str, limit: int = 8 * 1024 * 1024) -> bytes | None:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                if resp.status != 200:
                    logger.error("fetch %s -> HTTP %s", url, resp.status)
                    return None
                data = await resp.read()
    except Exception as exc:
        logger.error("fetch %s failed: %s", url, exc)
        return None
    if len(data) > limit:
        logger.error("payload too large: %s bytes", len(data))
        return None
    return data


async def set_teaser_secrets_active(active: bool) -> None:
    from cogs.economy import set_setting

    await set_setting(TEASER_ACTIVE_KEY, "1" if active else "0")
    logger.info("teaser_secrets_active = %s", active)


async def open_channel_for_everyone(guild: discord.Guild, dry_run: bool) -> None:
    channel = guild.get_channel(TEASER_CHANNEL_ID)
    if channel is None:
        try:
            channel = await guild.fetch_channel(TEASER_CHANNEL_ID)
        except discord.HTTPException as exc:
            logger.error("cannot fetch teaser channel: %s", exc)
            return
    if not isinstance(channel, discord.TextChannel):
        logger.error("channel %s is not a text channel", TEASER_CHANNEL_ID)
        return

    if dry_run:
        logger.info("[dry-run] would open %s (#%s) for @everyone", channel.id, channel.name)
        return

    overwrites = channel.overwrites_for(guild.default_role)
    overwrites.view_channel = True
    overwrites.read_message_history = True
    await channel.set_permissions(
        guild.default_role,
        overwrite=overwrites,
        reason="new_year_release: open teaser channel for everyone",
    )
    logger.info("opened #%s for @everyone", channel.name)


def build_announce_embed() -> discord.Embed:
    embed = discord.Embed(
        title="🎄 Новогоднее обновление",
        description=(
            "Сервер **разморожен**. Спасибо всем, кто искал подсказки, "
            "писал поздравления и не боялся нажать «ещё раз».\n\n"
            "**С Новым годом!** Пусть в этом сезоне будет больше тепла, "
            "войсов и своих ролей. 🎁"
        ),
        color=ANNOUNCE_COLOR,
    )

    embed.add_field(
        name="🎭 Свои роли",
        value=(
            "• Создай роль с названием, цветом и иконкой\n"
            "• Персональный тред управления: удалить / изменить / выдать\n"
            "• Выданная роль даёт права **даже без надевания**\n"
            "• `/myroles` — каталог и надеть/снять"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎙 Приватки",
        value=(
            "• У каждой своя-роли — **свой голосовой канал**\n"
            "• Владелец роли управляет доступом в войс\n"
            "• Удаление роли — канал уезжает вместе с ней"
        ),
        inline=False,
    )
    embed.add_field(
        name="✨ Сезонная экономика",
        value=(
            "• Баллы за войс и активность\n"
            "• `/balance`, `/top`\n"
            "• Дейлик-лотерея: два события в день → награда\n"
            "• Зимняя валюта — уже в ходу"
        ),
        inline=False,
    )
    embed.add_field(
        name="🖼 Внешний вид",
        value=(
            "• Новый аватар бота\n"
            "• Обновлённые стикеры сервера\n"
            "• Свежая атмосфера к празднику"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏆 Разморозка",
        value=(
            "Конкретные победители тизер-конкурса будут оглашены "
            "**на отдельном событии после праздников**. "
            "Следите за анонсами."
        ),
        inline=False,
    )
    embed.set_footer(text="Удачного года. Мы только разогреваемся.")
    return embed


async def post_announce(guild: discord.Guild, dry_run: bool) -> None:
    channel = guild.get_channel(TEASER_CHANNEL_ID)
    if channel is None:
        try:
            channel = await guild.fetch_channel(TEASER_CHANNEL_ID)
        except discord.HTTPException as exc:
            logger.error("cannot fetch channel for announce: %s", exc)
            return
    embed = build_announce_embed()
    if dry_run:
        logger.info("[dry-run] would post announce embed to #%s", getattr(channel, "name", "?"))
        logger.info("[dry-run] embed title=%r fields=%s", embed.title, len(embed.fields))
        return
    try:
        await channel.send(embed=embed)
        logger.info("announce posted to #%s", getattr(channel, "name", TEASER_CHANNEL_ID))
    except discord.HTTPException as exc:
        logger.error("announce send failed: %s", exc)


async def set_bot_avatar(bot: discord.Client, dry_run: bool) -> None:
    data = await fetch_bytes(AVATAR_URL)
    if not data:
        logger.error("avatar download failed — skip")
        return
    if dry_run:
        logger.info("[dry-run] would set avatar (%s bytes, gif)", len(data))
        return
    try:
        await bot.user.edit(avatar=data)
        logger.info("bot avatar updated")
    except discord.HTTPException as exc:
        logger.error("avatar edit failed: %s", exc)


class ReleaseClient(discord.Client):
    def __init__(self, dry_run: bool):
        intents = discord.Intents.default()
        intents.guilds = True
        super().__init__(intents=intents)
        self.dry_run = dry_run

    async def on_ready(self) -> None:
        logger.info("logged in as %s", self.user)
        guild = self.get_guild(GUILD_ID)
        if guild is None:
            logger.error("guild %s not found", GUILD_ID)
            await self.close()
            return

        await set_bot_avatar(self, self.dry_run)
        await open_channel_for_everyone(guild, self.dry_run)
        await post_announce(guild, self.dry_run)

        if self.dry_run:
            logger.info("[dry-run] teaser secrets would be turned OFF")
        else:
            await set_teaser_secrets_active(False)

        logger.info("release sequence finished")
        await self.close()


async def main(dry_run: bool) -> int:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        logger.error("DISCORD_TOKEN not set")
        return 1

    client = ReleaseClient(dry_run=dry_run)
    async with client:
        await client.start(token)
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ship the New Year update")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="log actions without changing Discord / settings",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(asyncio.run(main(args.dry_run)))
