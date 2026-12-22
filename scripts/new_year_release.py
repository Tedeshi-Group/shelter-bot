"""Release the New Year update in one shot.

    python scripts/new_year_release.py --dry-run
    python scripts/new_year_release.py

What it does (production):
  1. Sets bot avatar from New Year GIF.
  2. Opens news channel, role-create channel, and role-voice category for @everyone.
  3. Posts the Components V2 announcement with @everyone.
  4. Turns teaser secrets OFF (Setting teaser_secrets_active = 0).
  5. Flips daily_public_active = 1 so everyone gets dailies.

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
NEWS_CHANNEL_ID = 1582410522777624616
ROLE_CHANNEL_ID = 1582353163300896860
ROLE_VOICE_CATEGORY_ID = 1582456223004098699
AVATAR_URL = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/ready/newyear-avatar.gif"
)
TEASER_ACTIVE_KEY = "teaser_secrets_active"
DAILY_PUBLIC_KEY = "daily_public_active"
ANNOUNCE_BANNER = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/ready/banner-update-newyear.jpeg"
)

OPEN_CHANNEL_IDS = (
    NEWS_CHANNEL_ID,
    ROLE_CHANNEL_ID,
    ROLE_VOICE_CATEGORY_ID,
)

ANNOUNCE_TEXT = (
    "# Новогоднее обновление сервера\n"
    "Наконец-то я могу рассказать вам, что мы снова планируем развивать наше небольшое сообщество.\n"
    "### Приватные комнаты и роли\n"
    "Теперь вы можете организовать приватку, в которой рулите только ВЫ. Никаких правил там не действует, никаких ограничений и полная СВОбода действий.\n\n"
    "Каждая роль гарантирует появление войса, в котором вы можете делать что захотите и приглашать кого-угодно.\n\n"
    "Каждому активно-сидящему уже выдан жетон создания бесплатной роли. Осталось только придумать какую-нибудь крутую роль [В ЭТОМ КАНАЛЕ](https://ptb.discord.com/channels/1307622842048839731/1582353163300896860).\n"
    "### Баланс и очки и СИСТЕМА ВАЙПОВ\n"
    "Каждому сидящему на нашей зоне мы начисляем очки пропорционально просиженному. Да мы вернули механику, поэтому посмотреть свой баланс можно уже командой /balance\n\n"
    "За эти очки, пока-что, можно будет купить роли. В зимнем сезоне 26-27 мы насчитываем снежинки <:secretnewyearupdate2027:1582421636693500035>. Затем идёт весна 2027 года, которая закроет подсчёт снежинок и произойдёт сброс.\n\n"
    "Не пугайтесь, потому что конец сезона сопровождается подсчётом заработанного, сделанного и потраченного. Из этого составляется уровень который не сбрасывается никогда.\n"
    "### Стикеры и внешнее преображение\n"
    "На нашем сервере появился первый маскот, НИКИТА. Рады его присутствию и всегда надеемся на его заботу, ведь теперь именно он <@1393319998751117412> будет создавать голосовые каналы и следить за тем, чтобы всё работало.\n"
    "### Розыгрыш на три места по 500 рублей\n"
    "Для участия в розыгрыше вам необходимо отправить <:secretnewyearupdate2027:1582421636693500035> в https://ptb.discord.com/channels/1307622842048839731/1429769594037600267, а дальше всё подскажет <@1393319998751117412>"
)

# IS_COMPONENTS_V2 = 1 << 15
COMPONENTS_V2_FLAG = 32768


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


async def set_daily_public_active(active: bool) -> None:
    from cogs.economy import set_setting

    await set_setting(DAILY_PUBLIC_KEY, "1" if active else "0")
    logger.info("daily_public_active = %s", active)


async def open_for_everyone(guild: discord.Guild, channel_id: int, dry_run: bool) -> None:
    channel = guild.get_channel(channel_id)
    if channel is None:
        try:
            channel = await guild.fetch_channel(channel_id)
        except discord.HTTPException as exc:
            logger.error("cannot fetch channel %s: %s", channel_id, exc)
            return

    if dry_run:
        logger.info(
            "[dry-run] would open %s (#%s, %s) for @everyone",
            channel.id,
            channel.name,
            type(channel).__name__,
        )
        return

    overwrites = channel.overwrites_for(guild.default_role)
    overwrites.view_channel = True
    if isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.ForumChannel)):
        overwrites.read_message_history = True
    await channel.set_permissions(
        guild.default_role,
        overwrite=overwrites,
        reason="new_year_release: open channel for everyone",
    )
    logger.info("opened #%s for @everyone", channel.name)


def build_announce_payload() -> dict:
    return {
        "flags": COMPONENTS_V2_FLAG,
        "allowed_mentions": {"parse": ["everyone"]},
        "components": [
            {
                "type": 12,
                "items": [
                    {
                        "media": {"url": ANNOUNCE_BANNER},
                        "description": "Новогоднее обновление",
                        "spoiler": False,
                    }
                ],
            },
            {
                "type": 10,
                "content": f"@everyone\n\n{ANNOUNCE_TEXT}",
            },
        ],
    }


async def post_announce(guild: discord.Guild, token: str, dry_run: bool) -> None:
    channel = guild.get_channel(NEWS_CHANNEL_ID)
    if channel is None:
        try:
            channel = await guild.fetch_channel(NEWS_CHANNEL_ID)
        except discord.HTTPException as exc:
            logger.error("cannot fetch channel for announce: %s", exc)
            return

    if dry_run:
        logger.info(
            "[dry-run] would post Components V2 announce to #%s (%s bytes payload)",
            getattr(channel, "name", "?"),
            len(str(build_announce_payload())),
        )
        return

    payload = build_announce_payload()
    url = f"https://discord.com/api/v10/channels/{NEWS_CHANNEL_ID}/messages"
    headers = {
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.error("announce send failed: HTTP %s %s", resp.status, body[:500])
                    return
        logger.info("announce posted to #%s", getattr(channel, "name", NEWS_CHANNEL_ID))
    except Exception as exc:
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
    def __init__(self, dry_run: bool, token: str):
        intents = discord.Intents.default()
        intents.guilds = True
        super().__init__(intents=intents)
        self.dry_run = dry_run
        self.token = token

    async def on_ready(self) -> None:
        logger.info("logged in as %s", self.user)
        guild = self.get_guild(GUILD_ID)
        if guild is None:
            logger.error("guild %s not found", GUILD_ID)
            await self.close()
            return

        await set_bot_avatar(self, self.dry_run)
        for channel_id in OPEN_CHANNEL_IDS:
            await open_for_everyone(guild, channel_id, self.dry_run)
        await post_announce(guild, self.token, self.dry_run)

        if self.dry_run:
            logger.info("[dry-run] teaser secrets would be turned OFF")
            logger.info("[dry-run] daily_public_active would be set to 1")
        else:
            await set_teaser_secrets_active(False)
            await set_daily_public_active(True)

        logger.info("release sequence finished")
        await self.close()


async def main(dry_run: bool) -> int:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        logger.error("DISCORD_TOKEN not set")
        return 1

    client = ReleaseClient(dry_run=dry_run, token=token)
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
