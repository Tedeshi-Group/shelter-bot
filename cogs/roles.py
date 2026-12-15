import logging
import struct
from datetime import datetime, timezone

import discord
from discord.ext import commands
from sqlalchemy import delete, func, select

from config import ROLE_CREATE_COST
from database import AsyncSessionLocal
from models import CustomRole, User

logger = logging.getLogger(__name__)

ROLE_CHANNEL_ID = 1582353163300896860
MAX_ROLES_PER_USER = 5
ICON_MAX_BYTES = 256 * 1024
ICON_DIMENSION = 256
CREATE_ROLE_BANNER = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/create-role.jpg"
)

PANEL_CREATE_ID = "role_panel_create"
CONTROL_DELETE_ID = "role_control_delete"
CONTROL_EDIT_ID = "role_control_edit"
CONTROL_GIVE_ID = "role_control_give"

ICON_CREATE_UPLOAD_ID = "role_create_icon"
ICON_EDIT_UPLOAD_ID = "role_edit_icon"


def _parse_color(value: str) -> int | None:
    raw = value.strip().lstrip("#")
    if not raw:
        return None
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return None
    try:
        return int(raw, 16)
    except ValueError:
        return None


def _image_size(data: bytes) -> tuple[int, int] | None:
    """Width/height from PNG/GIF/JPEG/WebP headers. None if unrecognized."""
    if len(data) < 24:
        return None

    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])

    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])

    if data[:3] == b"\xff\xd8\xff":
        i = 2
        n = len(data)
        while i + 9 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if i + 4 > n:
                break
            seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 9 <= n:
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return w, h
                break
            i += 2 + seg_len
        return None

    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return w, h
        if chunk == b"VP8L" and len(data) >= 25:
            bits = struct.unpack("<I", data[21:25])[0]
            w = 1 + (bits & 0x3FFF)
            h = 1 + ((bits >> 14) & 0x3FFF)
            return w, h
        if chunk == b"VP8 " and len(data) >= 30:
            w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return w, h
        return None

    return None


def _icon_kind(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _validate_icon(data: bytes, content_type: str | None = None) -> str | None:
    """Return error message or None if icon is valid."""
    if not data:
        return "Пустой файл иконки."
    if len(data) > ICON_MAX_BYTES:
        return f"Иконка больше {ICON_MAX_BYTES // 1024}KB."
    kind = _icon_kind(data)
    if kind is None:
        return "Нужен PNG, JPG, WebP или GIF."
    if content_type and content_type.split(";")[0].strip().lower() not in (
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/webp",
        "image/gif",
    ):
        return "Нужен PNG, JPG, WebP или GIF."
    size = _image_size(data)
    if size is None:
        return "Не удалось прочитать размеры изображения."
    if size != (ICON_DIMENSION, ICON_DIMENSION):
        return f"Иконка должна быть {ICON_DIMENSION}×{ICON_DIMENSION}, сейчас {size[0]}×{size[1]}."
    return None


async def _get_or_create_user(db, discord_id: int, username: str) -> User:
    user = (await db.execute(
        select(User).where(User.discord_id == discord_id)
    )).scalar_one_or_none()
    if user is None:
        user = User(discord_id=discord_id, username=username)
        db.add(user)
        await db.flush()
    return user


async def _charge_role_create(user_discord_id: int) -> None:
    from cogs.economy import InsufficientPoints, currency_display, spend_points

    try:
        await spend_points(
            user_discord_id,
            ROLE_CREATE_COST,
            reason="role_create",
            source_type="role",
            source_id=None,
        )
    except InsufficientPoints as exc:
        from cogs.economy import currency_display, fmt_amount

        display = await currency_display()
        raise ValueError(
            f"Недостаточно: нужно {fmt_amount(ROLE_CREATE_COST, display)}."
        ) from exc


class RoleCreateModal(discord.ui.Modal):
    def __init__(self, cog: "Roles", draft: dict | None = None):
        super().__init__(title="Создать роль")
        self.cog = cog
        draft = draft or {}
        self.label_input = discord.ui.TextInput(
            label="Название роли",
            max_length=100,
            default=draft.get("label") or None,
        )
        self.color_input = discord.ui.TextInput(
            label="Цвет (hex)",
            placeholder="#FF00AA",
            max_length=7,
            default=draft.get("color") or None,
        )
        self.icon_input = discord.ui.FileUpload(
            custom_id=ICON_CREATE_UPLOAD_ID,
            required=True,
            min_values=1,
            max_values=1,
        )
        self.add_item(self.label_input)
        self.add_item(self.color_input)
        # Modal top-level allows only ActionRow/TextDisplay/Label — wrap FileUpload in Label.
        self.add_item(
            discord.ui.Label(
                text="Иконка роли",
                description="PNG/JPG/WebP/GIF, 256×256, ≤256KB",
                component=self.icon_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        label = self.label_input.value.strip()
        color = _parse_color(self.color_input.value)
        user_id = interaction.user.id

        if not label:
            self.cog.drafts[user_id] = {"label": label, "color": self.color_input.value.strip()}
            await interaction.response.send_message("Название роли не может быть пустым.", ephemeral=True)
            return
        if color is None:
            self.cog.drafts[user_id] = {"label": label, "color": self.color_input.value.strip()}
            await interaction.response.send_message(
                "Цвет должен быть hex, например `#FF00AA`.", ephemeral=True
            )
            return

        uploads = list(self.icon_input.values or [])
        if not uploads:
            self.cog.drafts[user_id] = {"label": label, "color": f"#{color:06X}"}
            await interaction.response.send_message("Прикрепи иконку роли.", ephemeral=True)
            return

        data = await uploads[0].read()
        icon_error = _validate_icon(data, uploads[0].content_type)
        if icon_error:
            self.cog.drafts[user_id] = {"label": label, "color": f"#{color:06X}"}
            await interaction.response.send_message(icon_error, ephemeral=True)
            return

        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        async with AsyncSessionLocal() as db:
            await _get_or_create_user(db, member.id, member.name)

            role_count = (await db.execute(
                select(func.count()).select_from(CustomRole).where(
                    CustomRole.owner_discord_id == member.id
                )
            )).scalar_one()
            if role_count >= MAX_ROLES_PER_USER:
                await interaction.response.send_message(
                    f"Лимит — {MAX_ROLES_PER_USER} ролей на пользователя.", ephemeral=True
                )
                return

            try:
                await _charge_role_create(member.id)
            except ValueError as exc:
                await interaction.response.send_message(str(exc), ephemeral=True)
                return

            try:
                role = await guild.create_role(
                    name=label,
                    color=color,
                    display_icon=data,
                    reason=f"Custom role by {member} ({member.id})",
                )
            except discord.HTTPException:
                from cogs.economy import add_points

                await add_points(
                    member.id,
                    ROLE_CREATE_COST,
                    reason="role_create_refund",
                )
                await interaction.response.send_message(
                    "Не удалось создать роль (проверь права буста L3 и формат иконки).",
                    ephemeral=True,
                )
                return

            await member.add_roles(role, reason="Custom role create")

            channel = guild.get_channel(ROLE_CHANNEL_ID)
            thread = None
            if channel is not None:
                try:
                    thread = await channel.create_thread(
                        name=label,
                        type=discord.ChannelType.private_thread,
                        reason=f"Custom role control: {label}",
                    )
                    await thread.add_user(member)
                except (discord.NotFound, discord.HTTPException):
                    thread = None

            control_thread_id = thread.id if thread else 0
            db.add(CustomRole(
                owner_discord_id=member.id,
                role_id=role.id,
                control_thread_id=control_thread_id,
                name=label,
                color=color,
            ))
            await db.commit()

        self.cog.drafts.pop(user_id, None)

        if thread is not None:
            embed = self.cog._role_embed(role, member)
            await thread.send(embed=embed, view=RoleControlView(self.cog))

        await interaction.response.send_message(
            f"Роль {role.mention} создана. Управление — в личном треде.",
            ephemeral=True,
        )


class RoleEditModal(discord.ui.Modal):
    def __init__(self, cog: "Roles", row: CustomRole, draft: dict | None = None):
        super().__init__(title="Изменить роль")
        self.cog = cog
        self.row_id = row.id
        self.role_id = row.role_id
        self.thread_id = row.control_thread_id
        draft = draft or {}
        self.label_input = discord.ui.TextInput(
            label="Название роли",
            max_length=100,
            default=draft.get("label") or row.name,
        )
        self.color_input = discord.ui.TextInput(
            label="Цвет (hex)",
            placeholder="#FF00AA",
            max_length=7,
            default=draft.get("color") or f"#{row.color:06X}",
        )
        self.icon_input = discord.ui.FileUpload(
            custom_id=ICON_EDIT_UPLOAD_ID,
            required=False,
            min_values=0,
            max_values=1,
        )
        self.add_item(self.label_input)
        self.add_item(self.color_input)
        self.add_item(
            discord.ui.Label(
                text="Иконка роли",
                description="Оставь пустым, чтобы не менять",
                component=self.icon_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        label = self.label_input.value.strip()
        color = _parse_color(self.color_input.value)
        user_id = interaction.user.id

        if not label:
            self.cog.drafts[user_id] = {"label": label, "color": self.color_input.value.strip()}
            await interaction.response.send_message("Название роли не может быть пустым.", ephemeral=True)
            return
        if color is None:
            self.cog.drafts[user_id] = {"label": label, "color": self.color_input.value.strip()}
            await interaction.response.send_message(
                "Цвет должен быть hex, например `#FF00AA`.", ephemeral=True
            )
            return

        uploads = list(self.icon_input.values or [])
        icon_bytes = None
        if uploads:
            icon_bytes = await uploads[0].read()
            icon_error = _validate_icon(icon_bytes, uploads[0].content_type)
            if icon_error:
                self.cog.drafts[user_id] = {"label": label, "color": f"#{color:06X}"}
                await interaction.response.send_message(icon_error, ephemeral=True)
                return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        role = guild.get_role(self.role_id)
        if role is None:
            await interaction.response.send_message("Роль не найдена на сервере.", ephemeral=True)
            return

        try:
            kwargs = {
                "name": label,
                "color": color,
                "reason": f"Custom role edit by {interaction.user}",
            }
            if icon_bytes is not None:
                kwargs["display_icon"] = icon_bytes
            await role.edit(**kwargs)
        except discord.HTTPException:
            await interaction.response.send_message("Не удалось изменить роль.", ephemeral=True)
            return

        async with AsyncSessionLocal() as db:
            row = (await db.execute(
                select(CustomRole).where(CustomRole.id == self.row_id)
            )).scalar_one_or_none()
            if row is not None:
                row.name = label
                row.color = color
                await db.commit()

        self.cog.drafts.pop(user_id, None)

        thread = guild.get_channel(self.thread_id) or guild.get_thread(self.thread_id)
        if isinstance(thread, discord.Thread):
            try:
                await thread.edit(name=label)
                await thread.send(embed=self.cog._role_embed(role, interaction.user))
            except (discord.NotFound, discord.HTTPException):
                pass

        await interaction.response.send_message(f"Роль {role.mention} обновлена.", ephemeral=True)


class RoleGiveModal(discord.ui.Modal):
    def __init__(self, cog: "Roles", role_id: int):
        super().__init__(title="Выдать роль")
        self.cog = cog
        self.role_id = role_id
        self.member_input = discord.ui.TextInput(
            label="Кому выдать (упоминание или ID)",
            placeholder="@участник или 1234567890",
            max_length=64,
        )
        self.add_item(self.member_input)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        raw = self.member_input.value.strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        if not digits:
            await interaction.response.send_message("Не удалось разобрать участника.", ephemeral=True)
            return

        member = guild.get_member(int(digits))
        if member is None:
            try:
                member = await guild.fetch_member(int(digits))
            except discord.HTTPException:
                await interaction.response.send_message("Участник не найден.", ephemeral=True)
                return

        role = guild.get_role(self.role_id)
        if role is None:
            await interaction.response.send_message("Роль не найдена.", ephemeral=True)
            return

        try:
            await member.add_roles(role, reason=f"Custom role give by {interaction.user}")
        except discord.HTTPException:
            await interaction.response.send_message("Не удалось выдать роль.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Роль {role.mention} выдана {member.mention}.", ephemeral=True
        )


class RolePanelCreateButton(discord.ui.Button):
    def __init__(self, cog: "Roles"):
        super().__init__(
            label="Создать роль",
            style=discord.ButtonStyle.primary,
            emoji="🎨",
            custom_id=PANEL_CREATE_ID,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        from cogs.unfreeze import ny_command_gate

        gate = await ny_command_gate(interaction.user.id)
        if gate is not None:
            await interaction.response.send_message(gate, ephemeral=True)
            return

        from cogs.economy import currency_display, fmt_amount, get_balance

        member = interaction.user
        balance = await get_balance(member.id)
        if balance < ROLE_CREATE_COST:
            display = await currency_display()
            await interaction.response.send_message(
                f"Недостаточно: нужно {fmt_amount(ROLE_CREATE_COST, display)}, "
                f"у тебя {fmt_amount(balance, display)}.",
                ephemeral=True,
            )
            return

        async with AsyncSessionLocal() as db:
            role_count = (await db.execute(
                select(func.count()).select_from(CustomRole).where(
                    CustomRole.owner_discord_id == member.id
                )
            )).scalar_one()
        if role_count >= MAX_ROLES_PER_USER:
            await interaction.response.send_message(
                f"Лимит — {MAX_ROLES_PER_USER} ролей на пользователя.", ephemeral=True
            )
            return

        draft = self.cog.drafts.get(member.id)
        await interaction.response.send_modal(RoleCreateModal(self.cog, draft))


class RolePanelView(discord.ui.View):
    def __init__(self, cog: "Roles"):
        super().__init__(timeout=None)
        self.add_item(RolePanelCreateButton(cog))


class RoleControlDeleteButton(discord.ui.Button):
    def __init__(self, cog: "Roles"):
        super().__init__(
            label="Удалить роль",
            style=discord.ButtonStyle.danger,
            emoji="🗑",
            custom_id=CONTROL_DELETE_ID,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        row = await self.cog._owned_role_for_channel(interaction)
        if row is None:
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        role = guild.get_role(row.role_id)
        if role is not None:
            try:
                await role.delete(reason=f"Custom role deleted by {interaction.user}")
            except discord.HTTPException:
                await interaction.response.send_message("Не удалось удалить Discord-роль.", ephemeral=True)
                return

        async with AsyncSessionLocal() as db:
            await db.execute(delete(CustomRole).where(CustomRole.id == row.id))
            await db.commit()

        await interaction.response.send_message("Роль удалена.", ephemeral=True)

        thread = interaction.channel
        if isinstance(thread, discord.Thread) and thread.id == row.control_thread_id:
            try:
                await thread.delete()
            except (discord.NotFound, discord.HTTPException):
                pass


class RoleControlEditButton(discord.ui.Button):
    def __init__(self, cog: "Roles"):
        super().__init__(
            label="Изменить роль",
            style=discord.ButtonStyle.secondary,
            emoji="✏",
            custom_id=CONTROL_EDIT_ID,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        row = await self.cog._owned_role_for_channel(interaction)
        if row is None:
            return
        draft = self.cog.drafts.get(interaction.user.id)
        await interaction.response.send_modal(RoleEditModal(self.cog, row, draft))


class RoleControlGiveButton(discord.ui.Button):
    def __init__(self, cog: "Roles"):
        super().__init__(
            label="Выдать роль",
            style=discord.ButtonStyle.success,
            emoji="➕",
            custom_id=CONTROL_GIVE_ID,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        row = await self.cog._owned_role_for_channel(interaction)
        if row is None:
            return
        await interaction.response.send_modal(RoleGiveModal(self.cog, row.role_id))


class RoleControlView(discord.ui.View):
    def __init__(self, cog: "Roles"):
        super().__init__(timeout=None)
        self.add_item(RoleControlDeleteButton(cog))
        self.add_item(RoleControlEditButton(cog))
        self.add_item(RoleControlGiveButton(cog))


class Roles(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.drafts: dict[int, dict] = {}
        self.bot.add_view(RolePanelView(self))
        self.bot.add_view(RoleControlView(self))

    def _role_embed(self, role: discord.Role, owner: discord.abc.User) -> discord.Embed:
        embed = discord.Embed(
            title=f"Роль {role.name}",
            description=(
                f"Владелец: {owner.mention}\n"
                f"Цвет: `#{role.color.value:06X}`\n"
                f"ID роли: `{role.id}`\n\n"
                "Кнопки ниже — только для владельца."
            ),
            color=role.color or discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        if role.icon:
            embed.set_thumbnail(url=role.icon.url)
        return embed

    async def _owned_role_for_channel(self, interaction: discord.Interaction) -> CustomRole | None:
        channel = interaction.channel
        thread_id = getattr(channel, "id", None)
        if thread_id is None:
            await interaction.response.send_message("Кнопка работает только в треде роли.", ephemeral=True)
            return None

        async with AsyncSessionLocal() as db:
            row = (await db.execute(
                select(CustomRole).where(CustomRole.control_thread_id == thread_id)
            )).scalar_one_or_none()

        if row is None:
            await interaction.response.send_message("Роль не найдена в БД.", ephemeral=True)
            return None
        if row.owner_discord_id != interaction.user.id:
            await interaction.response.send_message("Только владелец роли может ей управлять.", ephemeral=True)
            return None
        return row

    def _message_has_panel(self, message: discord.Message) -> bool:
        if message.author.id != self.bot.user.id:
            return False
        for row in message.components:
            for child in getattr(row, "children", []):
                if getattr(child, "custom_id", None) == PANEL_CREATE_ID:
                    return True
        return False

    async def _ensure_panel(self):
        guild = self.bot.get_guild(1307622842048839731) or (self.bot.guilds[0] if self.bot.guilds else None)
        if guild is None:
            return
        channel = guild.get_channel(ROLE_CHANNEL_ID)
        if channel is None:
            logger.warning("Role panel channel %s not found", ROLE_CHANNEL_ID)
            return

        async for message in channel.history(limit=50):
            if self._message_has_panel(message):
                return

        from cogs.economy import currency_display

        display = await currency_display()
        embed = discord.Embed(
            title="Своя ролька",
            description=(
                "Нажми **«Создать роль»**, чтобы завести персональную роль: "
                "название, цвет и иконка 256×256.\n"
                f"Стоимость: **{ROLE_CREATE_COST}** {display}. "
                f"Лимит: **{MAX_ROLES_PER_USER}** ролей."
            ),
            color=discord.Color.brand_red(),
        )
        embed.set_image(url=CREATE_ROLE_BANNER)
        await channel.send(embed=embed, view=RolePanelView(self))

    @commands.Cog.listener()
    async def on_ready(self):
        try:
            await self._ensure_panel()
        except Exception:
            logger.exception("Failed to ensure role panel")


async def setup(bot: commands.Bot):
    await bot.add_cog(Roles(bot))
