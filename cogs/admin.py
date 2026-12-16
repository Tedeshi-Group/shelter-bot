"""Admin-only slash commands: role management + point balance adjustments."""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import delete, select

from cogs.economy import (
    CURRENCY_EMOJI_KEY,
    add_points,
    currency_display,
    fmt_amount,
    get_setting,
    season_label,
    set_points,
    set_setting,
)
from database import AsyncSessionLocal
from models import CustomRole, User

logger = logging.getLogger(__name__)

ROLE_CHANNEL_ID = 1582353163300896860
_ROOT = Path(__file__).resolve().parents[1]
_RELEASE_SCRIPT = _ROOT / "scripts" / "new_year_release.py"
# Manual launch gate for the New Year release. Not logged, not echoed back.
_RELEASE_SECRET = "зеленский путин водка"
_RELEASE_OPENS_AT = datetime(2026, 12, 30, 0, 0, 0)  # naive UTC
_release_lock = asyncio.Lock()
_release_running = False


def _is_admin(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        return False
    return bool(interaction.user.guild_permissions.administrator)


def _normalize_currency_emoji(raw: str, guild: discord.Guild | None) -> str | None:
    """Parse emoji input into a renderable form (custom mention or unicode)."""
    raw = raw.strip()
    if not raw:
        return None

    # <:name:id> or <a:name:id>
    if raw.startswith("<") and raw.endswith(">"):
        return raw

    # name:id
    if ":" in raw and raw.split(":")[-1].isdigit():
        name, _, eid = raw.rpartition(":")
        name = name.lstrip("a").strip(":")
        if name:
            return f"<:{name}:{eid}>"

    # :name: or bare custom name — resolve on the guild
    name = raw.strip(":")
    if guild is not None:
        emoji = discord.utils.get(guild.emojis, name=name)
        if emoji is not None:
            return f"<:{emoji.name}:{emoji.id}>"

    # unicode / fallback: keep as typed if it looks like an emoji (non-ascii)
    if any(ord(ch) > 127 for ch in raw):
        return raw
    return None


async def _ensure_user(discord_id: int, username: str) -> None:
    async with AsyncSessionLocal() as db:
        user = (
            await db.execute(select(User).where(User.discord_id == discord_id))
        ).scalar_one_or_none()
        if user is None:
            db.add(User(discord_id=discord_id, username=username))
            await db.commit()


class Admin(commands.Cog):
    admin = app_commands.Group(
        name="admin",
        description="Админ-команды",
        default_permissions=discord.Permissions(administrator=True),
    )
    role = app_commands.Group(
        name="role",
        description="Управление кастомными ролями",
        parent=admin,
    )
    balance = app_commands.Group(
        name="balance",
        description="Изменение баллов",
        parent=admin,
    )
    valemoji = app_commands.Group(
        name="valemoji",
        description="Эмодзи валюты",
        parent=admin,
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # --- /admin role ------------------------------------------------------

    @role.command(name="delete", description="Удалить кастомную роль (Discord + БД + тред)")
    @app_commands.describe(role="Discord-роль")
    async def role_delete(self, interaction: discord.Interaction, role: discord.Role):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(select(CustomRole).where(CustomRole.role_id == role.id))
            ).scalar_one_or_none()
            if row is None:
                await interaction.response.send_message(
                    f"Роль `{role.id}` не найдена в `custom_roles`.", ephemeral=True
                )
                return
            thread_id = row.control_thread_id
            await db.execute(delete(CustomRole).where(CustomRole.id == row.id))
            await db.commit()

        try:
            await role.delete(reason=f"Admin role delete by {interaction.user}")
        except discord.HTTPException as exc:
            await interaction.response.send_message(
                f"Запись удалена, но Discord-роль не удалилась: {exc}", ephemeral=True
            )
            return

        guild = interaction.guild
        if guild is not None:
            thread = guild.get_channel_or_thread(thread_id)
            if isinstance(thread, discord.Thread):
                try:
                    await thread.delete()
                except (discord.NotFound, discord.HTTPException):
                    pass

        await interaction.response.send_message(
            f"Роль `{role.name}` удалена (Discord + БД + тред).", ephemeral=True
        )

    @role.command(name="refresh", description="Перезаписать embed управления во всех тредах ролей")
    async def role_refresh(self, interaction: discord.Interaction):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        roles_cog = interaction.client.get_cog("Roles")
        if roles_cog is None:
            await interaction.response.send_message("Ког Roles не загружен.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        count = await roles_cog.refresh_control_embeds(force=True)
        await interaction.followup.send(
            f"Обновлено embed в **{count}** тредах управления ролями.",
            ephemeral=True,
        )

    @role.command(name="add", description="Записать существующую роль в систему и выдать владельцу")
    @app_commands.describe(role_id="Discord ID роли", owner_member="Владелец роли")
    async def role_add(
        self,
        interaction: discord.Interaction,
        role_id: str,
        owner_member: discord.Member,
    ):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Только на сервере.", ephemeral=True)
            return

        try:
            rid = int(role_id.strip())
        except ValueError:
            await interaction.response.send_message("role_id должен быть числом (snowflake).", ephemeral=True)
            return

        role = guild.get_role(rid)
        if role is None:
            await interaction.response.send_message(f"Роль `{rid}` не найдена на сервере.", ephemeral=True)
            return

        async with AsyncSessionLocal() as db:
            exists = (
                await db.execute(select(CustomRole).where(CustomRole.role_id == rid))
            ).scalar_one_or_none()
        if exists is not None:
            await interaction.response.send_message(f"Роль `{rid}` уже в `custom_roles`.", ephemeral=True)
            return

        await _ensure_user(owner_member.id, owner_member.name)

        if role not in owner_member.roles:
            try:
                await owner_member.add_roles(role, reason=f"Admin role add by {interaction.user}")
            except discord.HTTPException as exc:
                await interaction.response.send_message(f"Не выдалась роль: {exc}", ephemeral=True)
                return

        channel = guild.get_channel(ROLE_CHANNEL_ID)
        if channel is None:
            await interaction.response.send_message(
                f"Канал управления {ROLE_CHANNEL_ID} не найден.", ephemeral=True
            )
            return

        try:
            thread = await channel.create_thread(
                name=role.name[:100],
                type=discord.ChannelType.private_thread,
                auto_archive_duration=1440,
                reason=f"Admin role add by {interaction.user}",
            )
            await thread.add_user(owner_member)
        except discord.HTTPException as exc:
            await interaction.response.send_message(f"Не создался тред: {exc}", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Роль «{role.name}»",
            description=(
                f"Владелец: <@{owner_member.id}>\n"
                f"Цвет: `#{role.color.value:06X}`\n"
                f"Discord role id: `{role.id}`\n\n"
                "Управление ролью — в этом треде (кнопки у бота)."
            ),
            color=role.color or discord.Color.blurple(),
        )
        embed.set_footer(text="Добавлено /admin role add")
        try:
            await thread.send(embed=embed)
        except discord.HTTPException:
            logger.warning("failed to send control embed for role %s", role.id)

        from cogs.roles import create_role_voice_channel, _upsert_grant

        voice_channel = await create_role_voice_channel(guild, role, owner_member)

        async with AsyncSessionLocal() as db:
            db.add(
                CustomRole(
                    owner_discord_id=owner_member.id,
                    role_id=role.id,
                    control_thread_id=thread.id,
                    voice_channel_id=voice_channel.id if voice_channel else None,
                    name=role.name[:100],
                    color=role.color.value,
                    icon_asset=None,
                )
            )
            await db.commit()

        await _upsert_grant(
            role_id=role.id,
            user_discord_id=owner_member.id,
            granted_by=interaction.user.id,
            worn=True,
        )

        voice_info = voice_channel.mention if voice_channel else "войс не создан"
        await interaction.response.send_message(
            f"Роль `{role.name}` записана, владелец {owner_member.mention}, "
            f"тред: {thread.mention}, войс: {voice_info}",
            ephemeral=True,
        )

    # --- /admin balance ----------------------------------------------------

    @balance.command(name="add", description="Изменить баллы (можно в минус)")
    @app_commands.describe(komu_member="Кому", count="Сколько (+/-)")
    async def balance_add(
        self,
        interaction: discord.Interaction,
        komu_member: discord.Member,
        count: int,
    ):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        await _ensure_user(komu_member.id, komu_member.name)
        new_balance = await add_points(
            komu_member.id, count, reason="admin_add", source_type="admin"
        )
        display = await currency_display()
        await interaction.response.send_message(
            f"Изменено **{count:+d}** ({season_label()}) для {komu_member.mention}. "
            f"Баланс: {fmt_amount(new_balance, display)}.",
            ephemeral=True,
        )

    @balance.command(name="set", description="Установить баланс")
    @app_commands.describe(komu_member="Кому", count="Новый баланс")
    async def balance_set(
        self,
        interaction: discord.Interaction,
        komu_member: discord.Member,
        count: int,
    ):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        await _ensure_user(komu_member.id, komu_member.name)
        new_balance = await set_points(komu_member.id, count, reason="admin_set")
        display = await currency_display()
        await interaction.response.send_message(
            f"Баланс {komu_member.mention} ({season_label()}): "
            f"{fmt_amount(new_balance, display)}.",
            ephemeral=True,
        )

    # --- /admin valemoji ---------------------------------------------------

    @valemoji.command(name="set", description="Задать эмодзи валюты")
    @app_commands.describe(emoji="Кастомный (<:name:id>), имя с сервера или unicode-эмодзи")
    async def valemoji_set(self, interaction: discord.Interaction, emoji: str):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return

        raw = emoji.strip()
        if not raw:
            await interaction.response.send_message("Пустой эмодзи.", ephemeral=True)
            return

        stored = _normalize_currency_emoji(raw, interaction.guild)
        if stored is None:
            await interaction.response.send_message(
                "Не разобрал эмодзи. Нужен `<:name:id>`, имя кастомного с сервера или unicode.",
                ephemeral=True,
            )
            return

        await set_setting(CURRENCY_EMOJI_KEY, stored)
        await interaction.response.send_message(
            f"Эмодзи валюты: {stored}", ephemeral=True
        )

    @valemoji.command(name="clear", description="Убрать эмодзи валюты (вернуть текстовый нейминг)")
    async def valemoji_clear(self, interaction: discord.Interaction):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return
        await set_setting(CURRENCY_EMOJI_KEY, None)
        display = await currency_display()
        await interaction.response.send_message(
            f"Эмодзи сброшен. Баланс будет показываться как «{display}».",
            ephemeral=True,
        )

    @valemoji.command(name="show", description="Текущий эмодзи валюты")
    async def valemoji_show(self, interaction: discord.Interaction):
        if not _is_admin(interaction):
            await interaction.response.send_message("Только для администраторов.", ephemeral=True)
            return
        current = await get_setting(CURRENCY_EMOJI_KEY)
        display = await currency_display()
        text = current if current else "(не задан — текстовый нейминг)"
        await interaction.response.send_message(
            f"Хранилище: `{text}`\nОтображение: {display}",
            ephemeral=True,
        )

    @app_commands.command(name="start", description="​")
    @app_commands.describe(secret="​")
    @app_commands.guild_only()
    async def start_cmd(self, interaction: discord.Interaction, secret: str) -> None:
        global _release_running

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if now < _RELEASE_OPENS_AT:
            await interaction.response.send_message("Неверный код.", ephemeral=True)
            return

        provided = " ".join((secret or "").split()).casefold()
        expected = " ".join(_RELEASE_SECRET.split()).casefold()
        if provided != expected:
            logger.info("/start rejected (bad secret) by %s", interaction.user.id)
            await interaction.response.send_message("Неверный код.", ephemeral=True)
            return

        if not _RELEASE_SCRIPT.is_file():
            await interaction.response.send_message(
                f"Скрипт не найден: `{_RELEASE_SCRIPT}`", ephemeral=True
            )
            return

        async with _release_lock:
            if _release_running:
                await interaction.response.send_message(
                    "Релиз уже выполняется, подожди завершения.", ephemeral=True
                )
                return
            _release_running = True

        await interaction.response.send_message(
            "Принято. Запускаю новогодний релиз…", ephemeral=True
        )
        logger.info("/start accepted by %s — running new_year_release.py", interaction.user.id)

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(_RELEASE_SCRIPT),
            cwd=str(_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=180)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            await interaction.followup.send("Таймаут запуска релиза (180с).", ephemeral=True)
            return
        finally:
            _release_running = False

        out = (stdout or b"").decode(errors="replace")[-1500:]
        err = (stderr or b"").decode(errors="replace")[-800:]
        code = proc.returncode
        if code == 0:
            await interaction.followup.send(
                f"✅ Релиз завершён (exit 0).\n```\n{out or 'ok'}\n```",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"❌ Релиз упал, exit {code}.\n```\n{err or out}\n```",
                ephemeral=True,
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
