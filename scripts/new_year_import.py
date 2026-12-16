#!/usr/bin/env python3
"""One-shot New Year import: guild stickers + existing custom roles.

Usage:
    python scripts/new_year_import.py --dry-run
    python scripts/new_year_import.py --stickers <url|path> [<url|path> ...]
    python scripts/new_year_import.py --skip-stickers --skip-roles

--dry-run is a TEST MODE with real, limited writes:
    * only the test sticker is uploaded;
    * only the test role pair is imported (owner TEST_OWNER_ID).
Full production run (no --dry-run) uses all ROLE_IMPORTS + --stickers.

Reads .env (DISCORD_TOKEN, GUILD_ID). Idempotent: stickers tracked in
scripts/new_year_import_state.json, roles skipped when role_id already
present in custom_roles.

Buttons sent into role control threads use the persistent custom_id
contract from cogs/roles.py (track B):
    role_control_delete / role_control_edit / role_control_give
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import discord
from dotenv import load_dotenv
from sqlalchemy import select

# Project root on sys.path so `database` / `models` resolve when run as script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import AsyncSessionLocal  # noqa: E402
from models import CustomRole, Setting, User  # noqa: E402

logger = logging.getLogger("new_year_import")

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID", "1307622842048839731"))
ROLE_CHANNEL_ID = 1582353163300896860

TEST_STICKER_URL = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/test-sticker.png"
)

# Production New Year stickers (full run without --dry-run).
NEW_YEAR_STICKERS: list[str] = [
    "https://bf0039b77167056edad220df38564682.bckt.ru/new-year-stickers/1.png",
    "https://bf0039b77167056edad220df38564682.bckt.ru/new-year-stickers/2.png",
    "https://bf0039b77167056edad220df38564682.bckt.ru/new-year-stickers/3.png",
    "https://bf0039b77167056edad220df38564682.bckt.ru/new-year-stickers/4.png",
]

STATE_PATH = Path(__file__).resolve().parent / "new_year_import_state.json"

STICKER_MAX_BYTES = 512 * 1024
STICKER_SIZE = 320
STICKER_NAME_RE = re.compile(r"^[a-z0-9_]{2,30}$")

# role_id -> owner user_id (from the New Year brief).
ROLE_IMPORTS: list[tuple[int, int]] = [
    (1556287404204367872, 513449703833075732),
    (1545838605728223252, 1014983304241479710),
    (1542172300994936862, 513323242988109855),
    (1459622342346018936, 260767666741051392),
]

# --dry-run (test mode): only this pair is imported, with real writes.
TEST_OWNER_ID = 664752111933718538
TEST_ROLE_ID = 1582401910273609798
TEST_ROLE_IMPORTS: list[tuple[int, int]] = [
    (TEST_ROLE_ID, TEST_OWNER_ID),
]
TEST_ROLE_FALLBACK_NAME = "тестовая-новогодняя"

# Custom currency emoji (displayed instead of seasonal text name).
CURRENCY_EMOJI_NAME = "new_year_currency"
CURRENCY_EMOJI_URL = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/new-year-stickers/1.png"
)
CURRENCY_EMOJI_KEY = "currency_emoji"

# Persistent custom_id contract with cogs/roles.py (track B).
BTN_DELETE_ID = "role_control_delete"
BTN_EDIT_ID = "role_control_edit"
BTN_GIVE_ID = "role_control_give"


# --- state -----------------------------------------------------------------

def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("state file unreadable, starting fresh: %s", STATE_PATH)
    return {"stickers": []}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# --- stickers -------------------------------------------------------------

def sanitize_sticker_name(source: str, index: int) -> str:
    """Build a Discord-safe sticker name from a path/URL or fallback."""
    stem = Path(source.split("?")[0]).stem.lower()
    name = re.sub(r"[^a-z0-9_]", "_", stem).strip("_")
    if len(name) < 2:
        name = f"sticker_{index}"
    return name[:30]


def fetch_sticker_bytes(source: str) -> bytes | None:
    """Load sticker payload from local path or HTTP(S) URL. None on failure."""
    if source.startswith(("http://", "https://")):
        try:
            with urllib.request.urlopen(source, timeout=30) as resp:  # noqa: S310
                data = resp.read(STICKER_MAX_BYTES + 1)
        except Exception as exc:
            logger.error("download failed %s: %s", source, exc)
            return None
    else:
        path = Path(source)
        if not path.is_file():
            logger.error("file not found: %s", source)
            return None
        data = path.read_bytes()

    if len(data) > STICKER_MAX_BYTES:
        logger.error("sticker too big (%d bytes): %s", len(data), source)
        return None
    return data


class RoleControlPreviewView(discord.ui.View):
    """Component payload only — handlers live in cogs/roles.py (track B)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Удалить роль",
        style=discord.ButtonStyle.danger,
        emoji="🗑",
        custom_id=BTN_DELETE_ID,
    )
    async def _delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Обработка кнопок — в боте (cogs/roles).", ephemeral=True
        )

    @discord.ui.button(
        label="Изменить роль",
        style=discord.ButtonStyle.secondary,
        emoji="✏",
        custom_id=BTN_EDIT_ID,
    )
    async def _edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Обработка кнопок — в боте (cogs/roles).", ephemeral=True
        )

    @discord.ui.button(
        label="Выдать роль",
        style=discord.ButtonStyle.success,
        emoji="➕",
        custom_id=BTN_GIVE_ID,
    )
    async def _give(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Обработка кнопок — в боте (cogs/roles).", ephemeral=True
        )


async def import_stickers(
    guild: discord.Guild | None,
    sources: list[str],
    dry_run: bool,
    state: dict,
) -> int:
    uploaded = 0
    known_names = {s.name for s in (guild.stickers if guild else [])}
    state_names = {entry.get("name") for entry in state.get("stickers", [])}
    limit = guild.sticker_limit if guild else 60
    current = len(guild.stickers) if guild else 0

    for index, source in enumerate(sources, start=1):
        name = sanitize_sticker_name(source, index)
        if name in known_names or name in state_names:
            logger.info("sticker %r already present, skip (%s)", name, source)
            continue

        if guild and current >= limit:
            logger.error("sticker slots full (%d/%d), skip %s", current, limit, source)
            continue

        data = fetch_sticker_bytes(source)
        if data is None:
            continue

        if guild is None:
            logger.error("no guild, cannot upload sticker %r", name)
            continue

        try:
            sticker_file = discord.File(io.BytesIO(data), filename=f"{name}.png")
            sticker = await guild.create_sticker(
                name=name,
                description=f"New Year {name}",
                emoji="🎄",
                file=sticker_file,
                reason="new_year_import",
            )
        except Exception as exc:
            logger.error("create_sticker %r failed: %s", name, exc)
            continue

        logger.info("uploaded sticker %r id=%s", sticker.name, sticker.id)
        state.setdefault("stickers", []).append(
            {"name": sticker.name, "id": sticker.id, "source": source}
        )
        known_names.add(sticker.name)
        current += 1
        uploaded += 1

    return uploaded


async def set_currency_emoji_setting(emoji_raw: str) -> None:
    """Persist <:name:id> in app_settings.currency_emoji."""
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(select(Setting).where(Setting.key == CURRENCY_EMOJI_KEY))
        ).scalar_one_or_none()
        if row is None:
            db.add(Setting(key=CURRENCY_EMOJI_KEY, value=emoji_raw[:255]))
        else:
            row.value = emoji_raw[:255]
        await db.commit()


async def import_currency_emoji(guild: discord.Guild | None, dry_run: bool) -> str | None:
    """Create the currency emoji on the guild and store its mention in DB."""
    if guild is None:
        logger.error("no guild, cannot create currency emoji")
        return None

    existing = discord.utils.get(guild.emojis, name=CURRENCY_EMOJI_NAME)
    if existing is not None:
        mention = f"<:{existing.name}:{existing.id}>"
        logger.info("currency emoji already present %s", mention)
        await set_currency_emoji_setting(mention)
        return mention

    data = fetch_sticker_bytes(CURRENCY_EMOJI_URL)
    if not data:
        logger.error("currency emoji image download failed")
        return None

    try:
        emoji = await guild.create_custom_emoji(
            name=CURRENCY_EMOJI_NAME,
            image=data,
            reason="new_year_import currency emoji",
        )
    except Exception as exc:
        logger.error("create_custom_emoji failed: %s", exc)
        return None

    mention = f"<:{emoji.name}:{emoji.id}>"
    logger.info("created currency emoji %s", mention)
    await set_currency_emoji_setting(mention)
    return mention


# --- custom roles ---------------------------------------------------------

def _custom_roles_table_missing(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no such table" in msg or "doesn't exist" in msg


async def role_already_imported(role_id: int) -> bool:
    async with AsyncSessionLocal() as db:
        try:
            row = (
                await db.execute(
                    select(CustomRole).where(CustomRole.role_id == role_id)
                )
            ).scalar_one_or_none()
        except Exception as exc:
            if _custom_roles_table_missing(exc):
                logger.warning("custom_roles table missing, treat role %s as new", role_id)
                return False
            raise
        return row is not None


async def get_or_create_user(user_id: int, username: str) -> None:
    async with AsyncSessionLocal() as db:
        user = (
            await db.execute(select(User).where(User.discord_id == user_id))
        ).scalar_one_or_none()
        if user is None:
            db.add(User(discord_id=user_id, username=username))
            await db.commit()
            logger.info("created User row for %s", user_id)


async def insert_custom_role(
    *,
    owner_discord_id: int,
    role_id: int,
    control_thread_id: int,
    name: str,
    color: int,
    voice_channel_id: int | None = None,
) -> None:
    """Insert via models.custom_role.CustomRole (schema owned by track B)."""
    async with AsyncSessionLocal() as db:
        db.add(
            CustomRole(
                owner_discord_id=owner_discord_id,
                role_id=role_id,
                control_thread_id=control_thread_id,
                voice_channel_id=voice_channel_id,
                name=name,
                color=color,
                icon_asset=None,
            )
        )
        await db.commit()


async def import_roles(
    guild: discord.Guild | None,
    dry_run: bool,
) -> int:
    imported = 0
    pairs = TEST_ROLE_IMPORTS if dry_run else ROLE_IMPORTS
    if dry_run:
        logger.info(
            "[dry-run] test mode: only role pair(s) %s (real writes)",
            pairs,
        )

    for role_id, owner_id in pairs:
        if await role_already_imported(role_id):
            logger.info("role %s already in custom_roles, skip", role_id)
            continue

        role_name = f"role-{role_id}"
        color_value = 0
        thread_id = 0
        role = None

        if guild is not None:
            role = guild.get_role(role_id)
            if role is None and dry_run:
                role = await guild.create_role(
                    name=TEST_ROLE_FALLBACK_NAME,
                    colour=discord.Colour.blurple(),
                    reason="new_year_import dry-run test",
                )
                logger.warning(
                    "role %s not found, created test role %s id=%s",
                    role_id,
                    role.name,
                    role.id,
                )
                role_id = role.id
            elif role is None:
                logger.warning("Discord role %s not found on guild, skip", role_id)
                continue

            role_name = role.name
            color_value = role.color.value

            owner = guild.get_member(owner_id)
            if owner is None:
                try:
                    owner = await guild.fetch_member(owner_id)
                except Exception as exc:
                    logger.warning("owner %s not found: %s", owner_id, exc)
                    continue

        if guild is None:
            logger.error("no guild, cannot import role %s", role_id)
            continue

        try:
            await get_or_create_user(owner_id, owner.name if owner else str(owner_id))
        except Exception as exc:
            logger.error("get_or_create_user %s failed: %s", owner_id, exc)
            continue

        if role not in owner.roles:
            try:
                await owner.add_roles(role, reason="new_year_import")
                logger.info("granted role %r to %s", role_name, owner_id)
            except Exception as exc:
                logger.error("add_roles failed for %s: %s", owner_id, exc)
                continue
        else:
            logger.info("owner %s already has role %r", owner_id, role_name)

        channel = guild.get_channel(ROLE_CHANNEL_ID)
        if channel is None:
            logger.error("role channel %s not found", ROLE_CHANNEL_ID)
            continue

        try:
            thread = await channel.create_thread(
                name=role_name[:100],
                type=discord.ChannelType.private_thread,
                auto_archive_duration=1440,
                reason="new_year_import",
            )
            await thread.add_user(owner)
            thread_id = thread.id
        except Exception as exc:
            logger.error("create_thread for %r failed: %s", role_name, exc)
            continue

        voice_channel = None
        try:
            from cogs.roles import _upsert_grant, create_role_voice_channel

            voice_channel = await create_role_voice_channel(guild, role, owner)
            await _upsert_grant(
                role_id=role.id,
                user_discord_id=owner.id,
                granted_by=owner.id,
                worn=True,
            )
            logger.info(
                "role voice for %r: %s",
                role_name,
                voice_channel.id if voice_channel else None,
            )
        except Exception as exc:
            logger.error("create_role_voice_channel failed for %r: %s", role_name, exc)

        embed = discord.Embed(
            title=f"Роль «{role_name}»",
            description=(
                f"Владелец: <@{owner_id}>\n"
                f"Цвет: `#{color_value:06X}`\n"
                f"Discord role id: `{role_id}`\n\n"
                "Управление ролью — кнопками ниже."
            ),
            color=color_value or discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text="Импортировано new_year_import.py")

        try:
            await thread.send(embed=embed, view=RoleControlPreviewView())
        except Exception as exc:
            logger.error("thread.send embed failed for %r: %s", role_name, exc)

        try:
            await insert_custom_role(
                owner_discord_id=owner_id,
                role_id=role_id,
                control_thread_id=thread_id,
                name=role_name[:100],
                color=color_value,
                voice_channel_id=voice_channel.id if voice_channel else None,
            )
        except Exception as exc:
            if _custom_roles_table_missing(exc):
                logger.error(
                    "custom_roles table missing — run alembic migration first "
                    "(orchestrator). thread %s created, DB row skipped for %s",
                    thread_id,
                    role_id,
                )
            else:
                logger.error("insert custom_roles failed for %s: %s", role_id, exc)
            continue

        logger.info(
            "imported role %r owner=%s role_id=%s thread=%s",
            role_name,
            owner_id,
            role_id,
            thread_id,
        )
        imported += 1

    return imported


# --- discord client -------------------------------------------------------

class ImportClient(discord.Client):
    def __init__(
        self,
        *,
        stickers: list[str],
        skip_stickers: bool,
        skip_roles: bool,
        skip_emoji: bool = True,
        dry_run: bool,
    ):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.members = True
        super().__init__(intents=intents)
        self.sticker_sources = stickers
        self.skip_stickers = skip_stickers
        self.skip_roles = skip_roles
        self.skip_emoji = skip_emoji
        self.dry_run = dry_run
        self.exit_code = 0

    async def on_ready(self):
        logger.info("logged in as %s (guilds=%d)", self.user, len(self.guilds))
        guild = self.get_guild(GUILD_ID)
        if guild is None:
            logger.error("guild %s not found", GUILD_ID)
            self.exit_code = 1
            await self.close()
            return

        state = load_state()
        try:
            if not self.skip_stickers:
                count = await import_stickers(guild, self.sticker_sources, self.dry_run, state)
                logger.info("stickers processed: %d", count)

            # Currency emoji is uploaded manually and already used in easter eggs.
            if not self.skip_emoji:
                mention = await import_currency_emoji(guild, self.dry_run)
                logger.info("currency emoji: %s", mention)
            else:
                logger.info("currency emoji import skipped")

            if not self.skip_roles:
                count = await import_roles(guild, self.dry_run)
                logger.info("roles imported: %d", count)
        except Exception:
            logger.exception("import failed")
            self.exit_code = 1
        finally:
            save_state(state)
            await self.close()


async def run_offline(
    stickers: list[str],
    skip_stickers: bool,
    skip_roles: bool,
    dry_run: bool = False,
) -> int:
    """Without token/network: print the planned action list (no writes)."""
    logger.info("offline plan (no DISCORD_TOKEN / no gateway) — no writes")
    if not skip_stickers:
        for index, source in enumerate(stickers, start=1):
            name = sanitize_sticker_name(source, index)
            logger.info("[plan] sticker: %r from %s", name, source)
    if not skip_roles:
        pairs = TEST_ROLE_IMPORTS if dry_run else ROLE_IMPORTS
        for role_id, owner_id in pairs:
            logger.info(
                "[plan] role: role_id=%s owner=%s → thread in %s + custom_roles",
                role_id,
                owner_id,
                ROLE_CHANNEL_ID,
            )
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="New Year one-shot import (stickers + roles)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="TEST MODE: real writes, but only test sticker + test role pair",
    )
    parser.add_argument(
        "--stickers",
        nargs="*",
        default=None,
        help="sticker sources (URL or local path); default: 4 New Year stickers (test sticker with --dry-run)",
    )
    parser.add_argument("--skip-stickers", action="store_true")
    parser.add_argument("--skip-roles", action="store_true")
    parser.add_argument(
        "--skip-emoji",
        action="store_true",
        default=True,
        help="skip currency emoji (already uploaded); default: on",
    )
    parser.add_argument(
        "--import-emoji",
        action="store_true",
        help="force currency emoji creation/import",
    )
    args = parser.parse_args(argv)
    if args.import_emoji:
        args.skip_emoji = False
    return args


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)-8s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args(argv)

    if args.stickers is None:
        args.stickers = list(NEW_YEAR_STICKERS) if not args.dry_run else [TEST_STICKER_URL]

    # --dry-run = restricted test mode: only the test sticker, real writes.
    stickers = [TEST_STICKER_URL] if args.dry_run else args.stickers
    if args.dry_run:
        logger.info(
            "[dry-run] test mode: sticker=%s, role pairs=%s (REAL writes)",
            TEST_STICKER_URL,
            TEST_ROLE_IMPORTS,
        )

    if args.dry_run and not DISCORD_TOKEN:
        return asyncio.run(
            run_offline(stickers, args.skip_stickers, args.skip_roles, dry_run=True)
        )

    if not DISCORD_TOKEN:
        logger.error("DISCORD_TOKEN not set (use --dry-run for offline plan)")
        return 1

    client = ImportClient(
        stickers=stickers,
        skip_stickers=args.skip_stickers,
        skip_roles=args.skip_roles,
        skip_emoji=args.skip_emoji,
        dry_run=args.dry_run,
    )
    try:
        client.run(DISCORD_TOKEN, log_handler=None)
    except Exception:
        logger.exception("client run failed")
        return 1
    return client.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
