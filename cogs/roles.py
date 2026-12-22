import logging
import re
import struct
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import delete, func, select

from config import ROLE_CREATE_COST, ROLE_VOICE_CATEGORY_ID
from database import AsyncSessionLocal
from models import CustomRole, User

logger = logging.getLogger(__name__)

ROLE_CHANNEL_ID = 1582353163300896860
_BOT_GUILDS: list = []
MAX_ROLES_PER_USER = 5
ICON_MAX_BYTES = 256 * 1024
ICON_DIMENSION = 256
CREATE_ROLE_BANNER = (
    "https://bf0039b77167056edad220df38564682.bckt.ru/ready/create-your-role.jpeg"
)

PANEL_CREATE_ID = "role_panel_create"
CONTROL_DELETE_ID = "role_control_delete"
CONTROL_EDIT_ID = "role_control_edit"
CONTROL_GIVE_ID = "role_control_give"
CLAIM_ROLE_PREFIX = "role_claim:"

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


def _normalize_icon(data: bytes) -> bytes:
    """Resize any square image to ICON_DIMENSION; pass 256×256 through unchanged."""
    if _image_size(data) == (ICON_DIMENSION, ICON_DIMENSION):
        return data

    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as img:
        img = img.convert("RGBA")
        img = img.resize((ICON_DIMENSION, ICON_DIMENSION), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, format="PNG", optimize=True)
        return out.getvalue()


def _validate_icon(data: bytes, content_type: str | None = None) -> tuple[bytes | None, str | None]:
    """Return (normalized_bytes, error). Square images are resized to 256×256."""
    if not data:
        return None, "Пустой файл иконки."
    kind = _icon_kind(data)
    if kind is None:
        return None, "Нужен PNG, JPG, WebP или GIF."
    if content_type and content_type.split(";")[0].strip().lower() not in (
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/webp",
        "image/gif",
    ):
        return None, "Нужен PNG, JPG, WebP или GIF."
    size = _image_size(data)
    if size is None:
        return None, "Не удалось прочитать размеры изображения."
    if size[0] != size[1]:
        return None, f"Иконка должна быть квадратной, сейчас {size[0]}×{size[1]}."
    try:
        data = _normalize_icon(data)
    except Exception:
        return None, "Не удалось обработать иконку."
    if len(data) > ICON_MAX_BYTES:
        return None, f"Иконка больше {ICON_MAX_BYTES // 1024}KB."
    return data, None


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
                description="Квадрат, PNG/JPG/WebP/GIF, ≤256KB. Ужмём до 256×256.",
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
        data, icon_error = _validate_icon(data, uploads[0].content_type)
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

            voice_channel = await create_role_voice_channel(guild, role, member)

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
                voice_channel_id=voice_channel.id if voice_channel else None,
                name=label,
                color=color,
            ))
            await db.commit()

        # Owner always wears their own role + has privileges.
        await _upsert_grant(
            role_id=role.id,
            user_discord_id=member.id,
            granted_by=member.id,
            worn=True,
        )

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
            icon_bytes, icon_error = _validate_icon(icon_bytes, uploads[0].content_type)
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

        # Privileges apply immediately — wearing (Discord role) is optional.
        await _upsert_grant(
            role_id=role.id,
            user_discord_id=member.id,
            granted_by=interaction.user.id,
            worn=False,
        )

        embed = discord.Embed(
            title="Тебе выдали роль",
            description=(
                f"{interaction.user.mention} выдал тебе роль **{role.name}** "
                f"({role.mention}).\n\n"
                "**Привилегии роли уже активны** (включая приватный войс).\n"
                "Нажми **«Забрать роль»**, если хочешь её надеть (показать на сервере)."
            ),
            color=role.color or discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        if role.icon:
            embed.set_thumbnail(url=role.icon.url)
        embed.set_footer(text=f"Роль ID {role.id}")

        view = RoleClaimView(role.id)

        try:
            await member.send(embed=embed, view=view)
        except discord.HTTPException:
            # Grant still stands; only the cosmetic claim DM failed.
            await interaction.response.send_message(
                f"Роль выдана {member.mention}, но не смог написать в ЛС "
                f"(закрытые ЛС). Привилегии уже работают.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"Роль {role.mention} выдана {member.mention} "
            f"(привилегии активны, надеть — по кнопке в ЛС).",
            ephemeral=True,
        )


def _bot_guild() -> discord.Guild | None:
    return discord.utils.get(_BOT_GUILDS, id=1307622842048839731) or (_BOT_GUILDS[0] if _BOT_GUILDS else None)


# --- per-role permanent voice channel ------------------------------------

MEMBER_VOICE_OVERWRITE = discord.PermissionOverwrite(
    view_channel=True,
    connect=True,
    speak=True,
    stream=True,
    use_voice_activation=True,
)

OWNER_VOICE_OVERWRITE = discord.PermissionOverwrite(
    view_channel=True,
    connect=True,
    speak=True,
    stream=True,
    use_voice_activation=True,
    manage_channels=True,
    move_members=True,
    mute_members=True,
    deafen_members=True,
    priority_speaker=True,
)


async def create_role_voice_channel(
    guild: discord.Guild,
    role: discord.Role,
    owner: discord.Member,
) -> discord.VoiceChannel | None:
    """Permanent private voice for one custom role. Grants = member overwrites."""
    from models import RoleGrant

    category = guild.get_channel(ROLE_VOICE_CATEGORY_ID)
    if not isinstance(category, discord.CategoryChannel):
        logger.warning("Role voice category %s not found", ROLE_VOICE_CATEGORY_ID)
        return None

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
        role: discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
            speak=True,
            stream=True,
            use_voice_activation=True,
        ),
        owner: OWNER_VOICE_OVERWRITE,
    }

    async with AsyncSessionLocal() as db:
        grants = (await db.execute(
            select(RoleGrant).where(RoleGrant.role_id == role.id)
        )).scalars().all()
    for grant in grants:
        if grant.user_discord_id == owner.id:
            continue
        member = guild.get_member(grant.user_discord_id)
        if member is not None:
            overwrites[member] = MEMBER_VOICE_OVERWRITE

    try:
        return await guild.create_voice_channel(
            name=role.name[:100],
            category=category,
            overwrites=overwrites,
            reason=f"Custom role voice for {role.name}",
        )
    except discord.HTTPException as exc:
        logger.error("create_role_voice_channel failed for %s: %s", role.id, exc)
        return None


async def sync_voice_access(
    guild: discord.Guild,
    voice_channel_id: int | None,
    member: discord.Member,
    *,
    allow: bool,
) -> None:
    """Allow/deny a granted member in the role voice channel."""
    if not voice_channel_id:
        return
    channel = guild.get_channel(voice_channel_id)
    if not isinstance(channel, discord.VoiceChannel):
        return
    try:
        if allow:
            await channel.set_permissions(member, overwrite=MEMBER_VOICE_OVERWRITE)
        else:
            await channel.set_permissions(member, overwrite=None)
    except discord.HTTPException as exc:
        logger.warning("sync_voice_access %s in %s failed: %s", member.id, voice_channel_id, exc)


async def delete_role_voice_channel(guild: discord.Guild, voice_channel_id: int | None) -> None:
    if not voice_channel_id:
        return
    channel = guild.get_channel(voice_channel_id)
    if isinstance(channel, discord.VoiceChannel):
        try:
            await channel.delete(reason="Custom role deleted")
        except discord.HTTPException as exc:
            logger.warning("delete role voice %s failed: %s", voice_channel_id, exc)


async def _upsert_grant(
    *,
    role_id: int,
    user_discord_id: int,
    granted_by: int,
    worn: bool,
) -> None:
    from models import RoleGrant

    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(RoleGrant).where(
                RoleGrant.role_id == role_id,
                RoleGrant.user_discord_id == user_discord_id,
            )
        )).scalar_one_or_none()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if row is None:
            db.add(RoleGrant(
                role_id=role_id,
                user_discord_id=user_discord_id,
                granted_by=granted_by,
                worn=worn,
                granted_at=now,
                worn_at=now if worn else None,
            ))
        else:
            row.worn = worn
            if worn:
                row.worn_at = now
        await db.commit()

    # Channel access follows the grant (privileges without wearing).
    guild = _bot_guild()
    if guild is not None:
        member = guild.get_member(user_discord_id)
        if member is not None:
            from models import CustomRole

            async with AsyncSessionLocal() as db:
                row = (await db.execute(
                    select(CustomRole).where(CustomRole.role_id == role_id)
                )).scalar_one_or_none()
            voice_id = row.voice_channel_id if row else None
            await sync_voice_access(guild, voice_id, member, allow=True)


async def has_role_privileges(user_discord_id: int, role_id: int) -> bool:
    """True if the user was given the role (regardless of wearing)."""
    from models import RoleGrant

    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(RoleGrant).where(
                RoleGrant.role_id == role_id,
                RoleGrant.user_discord_id == user_discord_id,
            )
        )).scalar_one_or_none()
    return row is not None


class RoleClaimButton(discord.ui.DynamicItem[discord.ui.Button], template=r"role_claim:(?P<role_id>[0-9]+)"):
    """Persistent DM button: equip an offered custom role (survives restarts)."""

    def __init__(self, role_id: int):
        super().__init__(
            discord.ui.Button(
                label="Забрать роль",
                style=discord.ButtonStyle.success,
                emoji="✅",
                custom_id=f"{CLAIM_ROLE_PREFIX}{role_id}",
            )
        )
        self.role_id = role_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match.group("role_id")))

    async def callback(self, interaction: discord.Interaction):
        await _handle_role_claim(interaction, self.role_id)


class RoleClaimView(discord.ui.View):
    """Immediate DM view (plain button). After restart DynamicItem takes over."""

    def __init__(self, role_id: int):
        super().__init__(timeout=None)
        self.role_id = role_id
        button = discord.ui.Button(
            label="Забрать роль",
            style=discord.ButtonStyle.success,
            emoji="✅",
            custom_id=f"{CLAIM_ROLE_PREFIX}{role_id}",
        )
        button.callback = self._on_claim  # type: ignore[method-assign]
        self.add_item(button)

    async def _on_claim(self, interaction: discord.Interaction):
        await _handle_role_claim(interaction, self.role_id)


async def _handle_role_claim(interaction: discord.Interaction, role_id: int) -> None:
    guild = interaction.client.get_guild(1307622842048839731)
    if guild is None and interaction.client.guilds:
        guild = interaction.client.guilds[0]
    if guild is None:
        await interaction.response.send_message("Сервер недоступен.", ephemeral=True)
        return

    role = guild.get_role(role_id)
    if role is None:
        await interaction.response.send_message("Роль уже удалена.", ephemeral=True)
        return

    member = guild.get_member(interaction.user.id)
    if member is None:
        try:
            member = await guild.fetch_member(interaction.user.id)
        except discord.HTTPException:
            await interaction.response.send_message("Тебя нет на сервере.", ephemeral=True)
            return

    if role in member.roles:
        await _upsert_grant(
            role_id=role.id,
            user_discord_id=member.id,
            granted_by=member.id,
            worn=True,
        )
        await interaction.response.send_message(
            f"Роль **{role.name}** уже надета.", ephemeral=True
        )
        return

    try:
        await member.add_roles(role, reason="Role worn from DM")
    except discord.HTTPException:
        await interaction.response.send_message(
            "Не удалось надеть роль (права бота?).", ephemeral=True
        )
        return

    await _upsert_grant(
        role_id=role.id,
        user_discord_id=member.id,
        granted_by=member.id,
        worn=True,
    )

    embed = discord.Embed(
        title="Роль надета",
        description=(
            f"Ты надел роль **{role.name}**. "
            f"Привилегии роли и так были активны — теперь её видно на сервере."
        ),
        color=role.color or discord.Color.green(),
    )
    if role.icon:
        embed.set_thumbnail(url=role.icon.url)

    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        try:
            await interaction.response.edit_message(embed=embed, view=None)
        except discord.HTTPException:
            await interaction.response.send_message(embed=embed, ephemeral=True)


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
        voice_id = row.voice_channel_id
        if role is not None:
            try:
                await role.delete(reason=f"Custom role deleted by {interaction.user}")
            except discord.HTTPException:
                await interaction.response.send_message("Не удалось удалить Discord-роль.", ephemeral=True)
                return

        await delete_role_voice_channel(guild, voice_id)

        async with AsyncSessionLocal() as db:
            await db.execute(delete(CustomRole).where(CustomRole.id == row.id))
            from models import RoleGrant

            await db.execute(delete(RoleGrant).where(RoleGrant.role_id == row.role_id))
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



# --- /myroles: user catalog of granted roles -----------------------------

def _worn_label(worn: bool) -> str:
    return "🟢 **ВКЛ**" if worn else "⚪ **ВЫКЛ**"


async def _user_grants(user_discord_id: int):
    from models import RoleGrant

    async with AsyncSessionLocal() as db:
        return (await db.execute(
            select(RoleGrant).where(RoleGrant.user_discord_id == user_discord_id)
        )).scalars().all()


class RoleToggleWearButton(discord.ui.Button):
    def __init__(self, role_id: int, currently_worn: bool):
        super().__init__(
            label="Снять роль" if currently_worn else "Надеть роль",
            style=discord.ButtonStyle.danger if currently_worn else discord.ButtonStyle.success,
            emoji="🛑" if currently_worn else "✨",
            custom_id=f"role_wear_toggle:{role_id}",
        )
        self.role_id = role_id
        self.currently_worn = currently_worn

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.client.get_guild(1307622842048839731) or (
            interaction.client.guilds[0] if interaction.client.guilds else None
        )
        if guild is None:
            await interaction.response.send_message("Сервер недоступен.", ephemeral=True)
            return

        member = guild.get_member(interaction.user.id)
        role = guild.get_role(self.role_id)
        if member is None or role is None:
            await interaction.response.send_message("Роль или участник не найдены.", ephemeral=True)
            return

        if not await has_role_privileges(member.id, role.id):
            await interaction.response.send_message("У тебя нет этой роли.", ephemeral=True)
            return

        want_wear = role not in member.roles
        try:
            if want_wear:
                await member.add_roles(role, reason="Toggle wear via /myroles")
            else:
                await member.remove_roles(role, reason="Toggle wear via /myroles")
        except discord.HTTPException:
            await interaction.response.send_message("Не получилось изменить роль.", ephemeral=True)
            return

        await _upsert_grant(
            role_id=role.id,
            user_discord_id=member.id,
            granted_by=member.id,
            worn=want_wear,
        )

        embed = await _role_card_embed(guild, role, member, worn=want_wear)
        view = discord.ui.View(timeout=120)
        view.add_item(RoleToggleWearButton(role.id, want_wear))
        await interaction.response.edit_message(embed=embed, view=view)


async def _role_card_embed(
    guild: discord.Guild,
    role: discord.Role,
    member: discord.Member,
    *,
    worn: bool,
) -> discord.Embed:
    from models import CustomRole

    embed = discord.Embed(
        title=role.name,
        description=f"Статус: {_worn_label(worn)}",
        color=role.color or discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    if role.icon:
        embed.set_thumbnail(url=role.icon.url)

    embed.add_field(name="Цвет", value=f"`#{role.color.value:06X}`", inline=True)
    embed.add_field(name="ID", value=f"`{role.id}`", inline=True)
    embed.add_field(name="Привилегии", value="Активны", inline=True)

    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(CustomRole).where(CustomRole.role_id == role.id)
        )).scalar_one_or_none()

    if row is not None:
        embed.add_field(name="Название", value=row.name, inline=True)
        embed.add_field(name="Владелец", value=f"<@{row.owner_discord_id}>", inline=True)
        if row.voice_channel_id:
            ch = guild.get_channel(row.voice_channel_id)
            voice_txt = ch.mention if ch else f"`{row.voice_channel_id}`"
            embed.add_field(name="Войс-канал", value=voice_txt, inline=True)

    embed.set_footer(text="Привилегии работают и без надевания · надеть/снять кнопкой ниже")
    return embed


class MyRolesSelect(discord.ui.Select):
    def __init__(self, grants):
        options = []
        # need discord role names — filled by caller with prebuilt options
        self._grant_map = {g.role_id: g for g in grants}
        super().__init__(
            placeholder="Выбери роль…",
            min_values=1,
            max_values=1,
            custom_id="myroles_select",
            options=options,
        )

    def set_options_from_guild(self, guild: discord.Guild):
        options = []
        for role_id, grant in self._grant_map.items():
            role = guild.get_role(role_id)
            if role is None:
                continue
            mark = "🟢" if grant.worn or role in (guild.get_member(grant.user_discord_id).roles if guild.get_member(grant.user_discord_id) else []) else "⚪"
            options.append(discord.SelectOption(
                label=role.name[:100],
                value=str(role_id),
                description=f"{'Надета' if grant.worn else 'Снята'} · id {role_id}",
                emoji="🟢" if grant.worn else "⚪",
            ))
        if not options:
            options.append(discord.SelectOption(label="Нет выданных ролей", value="none", emoji="💤"))
        self.options = options[:25]

    async def callback(self, interaction: discord.Interaction):
        if self.values and self.values[0] == "none":
            await interaction.response.send_message("Тебе пока не выдавали роли.", ephemeral=True)
            return

        role_id = int(self.values[0])
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Только на сервере.", ephemeral=True)
            return

        role = guild.get_role(role_id)
        member = guild.get_member(interaction.user.id)
        if role is None or member is None:
            await interaction.response.send_message("Роль не найдена.", ephemeral=True)
            return

        grant = self._grant_map.get(role_id)
        worn = bool(grant and grant.worn) or (role in member.roles)

        embed = await _role_card_embed(guild, role, member, worn=worn)
        view = discord.ui.View(timeout=120)
        view.add_item(RoleToggleWearButton(role.id, worn))
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class MyRolesView(discord.ui.View):
    def __init__(self, grants, guild: discord.Guild | None = None):
        super().__init__(timeout=180)
        select = MyRolesSelect(grants)
        if guild is not None:
            select.set_options_from_guild(guild)
        self.add_item(select)


class Roles(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.drafts: dict[int, dict] = {}
        self.bot.add_view(RolePanelView(self))
        self.bot.add_view(RoleControlView(self))

    @app_commands.command(name="myroles", description="Твои выданные роли: инфо, надеть / снять")
    async def myroles(self, interaction: discord.Interaction):
        from cogs.unfreeze import ny_command_gate

        gate = await ny_command_gate(interaction.user.id)
        if gate is not None:
            embed = discord.Embed(description=gate, color=discord.Color.blue())
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        grants = await _user_grants(interaction.user.id)
        guild = interaction.guild

        embed = discord.Embed(
            title="🎭 Твои роли",
            description=(
                "Здесь лежат все роли, которые тебе **выдавали**.\n"
                "Выбери роль ниже, чтобы посмотреть детали и **надеть / снять** её.\n\n"
                "🟢 — надета · ⚪ — снята (привилегии всё равно работают)"
            ),
            color=discord.Color.purple(),
            timestamp=datetime.now(timezone.utc),
        )
        if guild is not None:
            shown = []
            for g in grants[:15]:
                role = guild.get_role(g.role_id)
                if role is None:
                    continue
                mark = "🟢" if (g.worn or role in interaction.user.roles) else "⚪"
                shown.append(f"{mark} **{role.name}**")
            if shown:
                embed.add_field(name="Список", value="\n".join(shown), inline=False)
            else:
                embed.add_field(name="Список", value="_Пока пусто — попроси, чтобы тебе выдали роль._", inline=False)
        embed.set_footer(text="Привилегии роли активны и без надевания")

        view = MyRolesView(grants, guild)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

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

    async def refresh_control_embeds(self, limit: int = 50, *, force: bool = False) -> int:
        """Repost control embed + buttons into every custom-role thread.

        Used after UI changes so old threads get a live view.
        force=True always posts a new embed (admin refresh).
        """
        guild = self.bot.get_guild(1307622842048839731) or (self.bot.guilds[0] if self.bot.guilds else None)
        if guild is None:
            return 0

        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(CustomRole).order_by(CustomRole.id.desc()).limit(limit)
            )).scalars().all()

        updated = 0
        for row in rows:
            thread = guild.get_channel(row.control_thread_id) or guild.get_thread(row.control_thread_id)
            if not isinstance(thread, discord.Thread):
                logger.warning("control thread %s missing for role %s", row.control_thread_id, row.role_id)
                continue

            role = guild.get_role(row.role_id)
            owner = guild.get_member(row.owner_discord_id)
            if role is None:
                logger.warning("discord role %s missing", row.role_id)
                continue

            embed = self._role_embed(role, owner or guild.me)
            voice = guild.get_channel(row.voice_channel_id) if row.voice_channel_id else None
            if voice is not None:
                embed.add_field(name="Войс-канал", value=voice.mention, inline=True)

            try:
                # Remove previous control embeds so the thread stays clean.
                deleted = 0
                async for message in thread.history(limit=50):
                    if message.author.id != self.bot.user.id:
                        continue
                    ids = set()
                    for comp in message.components:
                        for child in getattr(comp, "children", []):
                            cid = getattr(child, "custom_id", None)
                            if cid:
                                ids.add(cid)
                    is_control = (
                        CONTROL_DELETE_ID in ids
                        or CONTROL_EDIT_ID in ids
                        or CONTROL_GIVE_ID in ids
                        or (message.embeds and (message.embeds[0].title or "").startswith("Роль"))
                    )
                    if not is_control:
                        continue
                    try:
                        await message.delete()
                        deleted += 1
                    except discord.HTTPException:
                        pass

                await thread.send(embed=embed, view=RoleControlView(self))
                updated += 1
                logger.debug("thread %s: deleted %s old embeds", thread.id, deleted)
            except (discord.NotFound, discord.HTTPException) as exc:
                logger.warning("failed to refresh embed in thread %s: %s", thread.id, exc)

        logger.info("Refreshed %s role control embeds (force=%s)", updated, force)
        return updated

    @commands.Cog.listener()
    async def on_ready(self):
        try:
            await self._ensure_panel()
        except Exception:
            logger.exception("Failed to ensure role panel")
        try:
            await self.refresh_control_embeds()
        except Exception:
            logger.exception("Failed to refresh role control embeds")


async def setup(bot: commands.Bot):
    global _BOT_GUILDS
    _BOT_GUILDS = bot.guilds
    bot.add_dynamic_items(RoleClaimButton)
    await bot.add_cog(Roles(bot))
