"""Pre-New-Year teaser contest: hidden interactions that 'unfreeze' the server.

Secrets (first hit counts):
  secret_emoji   — :secretnewyearupdate2027: in the general chat / as a reaction
  thaw_word      — 'разморозь' / 'оттепель' / 'unfreeze' in the general chat
  snowflake      — lone ❄/❄️/⛄/☃ in the general chat
  dm_code        — DM the bot a freeze/thaw code phrase
  unfreeze       — complete the /balance-style unfreeze easter egg

Any first secret unlocks the final stage: DM embed + button to file
secret New Year greetings, delivered at local midnight of the friend.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from discord.ext import commands, tasks
from sqlalchemy import func, select

from database import AsyncSessionLocal
from models import NewYearGreeting, TeaserEntry

logger = logging.getLogger(__name__)

GENERAL_CHANNEL_ID = 1429769594037600267
TEASER_CHANNEL_ID = 1582410522777624616
SECRET_EMOJI_NAME = "secretnewyearupdate2027"
FINAL_UNLOCK_KEY = "final_unlock"
TEASER_ACTIVE_KEY = "teaser_secrets_active"

# Local New Year midnight for greetings (recipient TZ).
NEW_YEAR_LOCAL = datetime(2027, 1, 1, 0, 0, 0)

_EMOJI_TOKEN_RE = re.compile(r"<a?:([a-zA-Z0-9_]{2,64}):\d+>")
_EMOJI_SHORT_RE = re.compile(rf"(?<!\w):({re.escape(SECRET_EMOJI_NAME)}):(?!\w)", re.I)

_THAW_WORDS = ("размороз", "оттепел", "unfreeze", "растопи лёд", "растопи лед")
_SNOW_CHARS = set("❄❄️⛄☃")
_DM_CODES = ("разморозь сервер", "secretnewyearupdate2027", "оттайка", "тайное условие")

_TZ_ALIASES = {
    "МСК": 180,
    "MSK": 180,
    "UTC": 0,
    "GMT": 0,
}

DM_HINTS = {
    "secret_emoji": "Ты отправил секретный смайлик — видимо, валюта обновления уже среди нас.",
    "thaw_word": "Слово разморозки принято. Иногда достаточно просто сказать.",
    "snowflake": "Один снежок — уже сигнал. Но лёд не растает от одного символа.",
    "dm_code": "Приватный код принят. Некоторые двери открываются только в личке.",
    "unfreeze": "Ты дошёл до конца разморозки. Часть сервера уже твоя.",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def record_secret(user_discord_id: int, secret_key: str) -> bool:
    """Record a secret find. Returns True if this is the first time."""
    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(
                select(TeaserEntry.id).where(
                    TeaserEntry.user_discord_id == user_discord_id,
                    TeaserEntry.secret_key == secret_key,
                )
            )
        ).first()
        if existing is not None:
            return False
        db.add(TeaserEntry(user_discord_id=user_discord_id, secret_key=secret_key))
        await db.commit()
        logger.info("teaser secret %s found by %s", secret_key, user_discord_id)
        return True


async def secrets_found(user_discord_id: int) -> list[str]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(TeaserEntry.secret_key).where(
                    TeaserEntry.user_discord_id == user_discord_id
                )
            )
        ).scalars().all()
        return list(rows)


async def has_final_access(user_discord_id: int) -> bool:
    return FINAL_UNLOCK_KEY in await secrets_found(user_discord_id)


async def count_user_greetings(user_discord_id: int) -> int:
    async with AsyncSessionLocal() as db:
        return (
            await db.execute(
                select(func.count(NewYearGreeting.id)).where(
                    NewYearGreeting.author_discord_id == user_discord_id
                )
            )
        ).scalar_one()


async def teaser_secrets_active() -> bool:
    """Secrets stay on until new_year_release turns the Setting off."""
    from cogs.economy import get_setting

    raw = await get_setting(TEASER_ACTIVE_KEY)
    return raw != "0"


def parse_tz_offset_minutes(raw: str, when: datetime | None = None) -> int | None:
    """Parse '+3', 'UTC+3', 'UTC-5:30', 'Europe/Moscow', 'МСК' → minutes east of UTC."""
    s = (raw or "").strip()
    if not s:
        return None
    key = s.upper().replace(" ", "")
    if key in _TZ_ALIASES:
        return _TZ_ALIASES[key]

    # IANA name
    try:
        tz = ZoneInfo(s)
        moment = when or NEW_YEAR_LOCAL
        aware = moment.replace(tzinfo=tz)
        offset = aware.utcoffset()
        if offset is not None:
            return int(offset.total_seconds() // 60)
    except (ZoneInfoNotFoundError, Exception):
        pass

    m = re.fullmatch(
        r"(?:UTC|GMT)?([+-]?)(\d{1,2})(?::([0-5]\d))?",
        key,
    )
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    hours = int(m.group(2))
    minutes = int(m.group(3) or 0)
    if hours > 14:
        return None
    return sign * (hours * 60 + minutes)


def new_year_deliver_at(offset_minutes: int) -> datetime:
    """UTC timestamp of 2027-01-01 00:00 in a fixed-offset timezone."""
    return (
        datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc) - timedelta(minutes=offset_minutes)
    ).replace(tzinfo=None)


def _message_has_secret_emoji(message: discord.Message) -> bool:
    content = message.content or ""
    for name in _EMOJI_TOKEN_RE.findall(content):
        if name.lower() == SECRET_EMOJI_NAME:
            return True
    if _EMOJI_SHORT_RE.search(content):
        return True
    for emoji in getattr(message, "emojis", []) or []:
        if getattr(emoji, "name", "").lower() == SECRET_EMOJI_NAME:
            return True
    for sticker in message.stickers or []:
        if (sticker.name or "").lower() == SECRET_EMOJI_NAME:
            return True
    return False


def _message_has_thaw_word(message: discord.Message) -> bool:
    content = (message.content or "").lower()
    return any(w in content for w in _THAW_WORDS)


def _message_is_lone_snowflake(message: discord.Message) -> bool:
    content = (message.content or "").strip()
    if not content:
        return False
    stripped = "".join(ch for ch in content if not ch.isspace())
    return bool(stripped) and all(ch in _SNOW_CHARS for ch in stripped)


def _dm_code_hit(text: str) -> bool:
    low = (text or "").lower()
    return any(code in low for code in _DM_CODES)


def _parse_member(guild: discord.Guild | None, raw: str) -> discord.Member | None:
    if guild is None:
        return None
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        # try mention already covered by digits; try display name
        low = raw.strip().lower()
        for member in guild.members:
            if member.display_name.lower() == low or member.name.lower() == low:
                return member
        return None
    return guild.get_member(int(digits))


class GreetingModal(discord.ui.Modal, title="Тайное поздравление"):
    def __init__(self, bot: commands.Bot):
        super().__init__(title="Тайное поздравление", custom_id="teaser:greeting_modal")
        self.bot = bot

        self.recipient = discord.ui.TextInput(
            label="Получатель (упоминание или ID)",
            placeholder="@друг или 1234567890",
            max_length=64,
        )
        self.tz_input = discord.ui.TextInput(
            label="Часовой пояс получателя",
            placeholder="+3, UTC+3, UTC-5:30, Europe/Moscow, МСК",
            max_length=64,
        )
        self.body_input = discord.ui.TextInput(
            label="Поздравление",
            style=discord.TextStyle.paragraph,
            placeholder="То, что он прочтёт ровно в полночь по своему времени…",
            max_length=2000,
        )
        self.add_item(self.recipient)
        self.add_item(self.tz_input)
        self.add_item(self.body_input)

        self.anonymous = discord.ui.Checkbox(
            custom_id="teaser:greeting_anonymous",
            default=False,
        )
        self.add_item(
            discord.ui.Label(
                text="Анонимное поздравление",
                description="Имя отправителя не будет показано",
                component=self.anonymous,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = self.bot.get_guild(int(os.getenv("GUILD_ID", "1307622842048839731")))
        member = _parse_member(guild, self.recipient.value)
        if member is None:
            await interaction.response.send_message(
                "Не удалось найти получателя. Укажи упоминание или ID участника сервера.",
                ephemeral=True,
            )
            return
        if member.bot:
            await interaction.response.send_message(
                "Ботам не доставляют тайные поздравления.",
                ephemeral=True,
            )
            return
        if member.id == interaction.user.id:
            await interaction.response.send_message(
                "Поздравление нужно оформить другому жителю.",
                ephemeral=True,
            )
            return

        offset = parse_tz_offset_minutes(self.tz_input.value)
        if offset is None:
            await interaction.response.send_message(
                "Не понял часовой пояс. Примеры: `+3`, `UTC-5:30`, `Europe/Moscow`, `МСК`.",
                ephemeral=True,
            )
            return

        deliver_at = new_year_deliver_at(offset)
        body = self.body_input.value.strip()
        if not body:
            await interaction.response.send_message("Поздравление пустое.", ephemeral=True)
            return

        async with AsyncSessionLocal() as db:
            db.add(
                NewYearGreeting(
                    author_discord_id=interaction.user.id,
                    recipient_discord_id=member.id,
                    recipient_tz=self.tz_input.value.strip()[:64],
                    utc_offset_minutes=offset,
                    body=body,
                    anonymous=bool(getattr(self.anonymous, "value", False)),
                    deliver_at=deliver_at,
                )
            )
            await db.commit()

        when = deliver_at.strftime("%d.%m.%Y %H:%M UTC")
        anon = "анонимно" if getattr(self.anonymous, "value", False) else "от твоего имени"
        await interaction.response.send_message(
            f"✅ Поздравление для {member.mention} записано ({anon}).\n"
            f"Доставка — **{when}** (полночь по его поясу).\n"
            f"Розыгрыш 3 × 500 ₽ — для тех, кто оформил хотя бы одно.",
            ephemeral=True,
        )


class FinalGreetView(discord.ui.View):
    def __init__(self, bot: commands.Bot | None = None):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Оформить поздравления",
        style=discord.ButtonStyle.success,
        custom_id="teaser:final_greet",
        emoji="🎁",
    )
    async def greet(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = self.bot or interaction.client
        await interaction.response.send_modal(GreetingModal(bot))


async def note_secret(
    user: discord.abc.User | int,
    secret_key: str,
    bot: commands.Bot | None = None,
) -> bool:
    """Shared entry: record a find, unlock final stage on first secret."""
    if not await teaser_secrets_active():
        return False

    if isinstance(user, int):
        user_id = user
        resolved = None
    else:
        user_id = user.id
        resolved = user

    is_new = await record_secret(user_id, secret_key)
    found = await secrets_found(user_id)

    client = bot
    if client is None:
        from cogs.economy import _bot as economy_bot

        client = economy_bot

    if resolved is None and client is not None:
        resolved = client.get_user(user_id)
        if resolved is None:
            try:
                resolved = await client.fetch_user(user_id)
            except discord.HTTPException:
                resolved = None

    if FINAL_UNLOCK_KEY not in found:
        await record_secret(user_id, FINAL_UNLOCK_KEY)
        if resolved is not None:
            embed = discord.Embed(
                title="🧊 Финальный этап разморозки",
                description=(
                    "Молодец, ты приблизил сервер к разморозке обновления.\n\n"
                    "Чтобы участвовать в розыгрыше на **3 × 500 ₽** "
                    "(эквивалент на любую валюту), напиши тайные поздравления "
                    "хотя бы одному жителю сервера.\n"
                    "Они придут **ровно в полночь Нового года** "
                    "по местному времени друга."
                ),
                color=0x88C8FF,
            )
            embed.set_footer(text="Нажми кнопку ниже, чтобы оформить поздравление.")
            try:
                await resolved.send(embed=embed, view=FinalGreetView(client))
            except discord.HTTPException:
                logger.info("cannot DM final stage to %s", user_id)
    elif is_new and resolved is not None:
        hint = DM_HINTS.get(secret_key, "")
        text = "🎉 Поздравляю — тайное условие выполнено.\nЛёд треснул."
        if hint:
            text = f"{text}\n\n_{hint}_"
        try:
            await resolved.send(text)
        except discord.HTTPException:
            logger.info("cannot DM %s about teaser secret %s", user_id, secret_key)
    return is_new


class Teaser(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_view(FinalGreetView(self.bot))
        if not self.deliver_greetings.is_running():
            self.deliver_greetings.start()

    async def cog_unload(self) -> None:
        self.deliver_greetings.cancel()

    async def note(self, user: discord.abc.User, secret_key: str) -> bool:
        return await note_secret(user, secret_key, self.bot)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return

        if isinstance(message.channel, discord.DMChannel):
            if _dm_code_hit(message.content):
                await self.note(message.author, "dm_code")
            return

        if message.guild is None or message.channel.id != GENERAL_CHANNEL_ID:
            return

        if _message_has_secret_emoji(message):
            await self.note(message.author, "secret_emoji")
        if _message_has_thaw_word(message):
            await self.note(message.author, "thaw_word")
        if _message_is_lone_snowflake(message):
            await self.note(message.author, "snowflake")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if self.bot.user is not None and payload.user_id == self.bot.user.id:
            return
        emoji_name = (payload.emoji.name or "").lower()
        if emoji_name != SECRET_EMOJI_NAME:
            return
        if payload.channel_id not in (GENERAL_CHANNEL_ID, TEASER_CHANNEL_ID):
            return
        user = self.bot.get_user(payload.user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(payload.user_id)
            except discord.HTTPException:
                return
        await self.note(user, "secret_emoji")

    @tasks.loop(seconds=30)
    async def deliver_greetings(self) -> None:
        now = _utc_now()
        async with AsyncSessionLocal() as db:
            pending = (
                await db.execute(
                    select(NewYearGreeting).where(
                        NewYearGreeting.delivered_at.is_(None),
                        NewYearGreeting.deliver_at <= now,
                    )
                )
            ).scalars().all()
            for row in pending:
                user = self.bot.get_user(row.recipient_discord_id)
                if user is None:
                    try:
                        user = await self.bot.fetch_user(row.recipient_discord_id)
                    except discord.HTTPException:
                        row.delivered_at = now
                        continue

                if row.anonymous:
                    footer = "Тебе пришло тайное поздравление 🎁"
                else:
                    footer = f"От <@{row.author_discord_id}> 🎁"

                embed = discord.Embed(
                    title="🎄 Тайное поздравление",
                    description=row.body,
                    color=0x88C8FF,
                )
                embed.set_footer(text=footer if row.anonymous else "С Новым годом!")
                content = None if row.anonymous else f"🎁 Тебе поздравление от <@{row.author_discord_id}>"
                try:
                    await user.send(content=content, embed=embed)
                    row.delivered_at = now
                except discord.HTTPException:
                    logger.info("cannot deliver greeting %s to %s", row.id, row.recipient_discord_id)
            await db.commit()

    @deliver_greetings.before_loop
    async def before_deliver(self) -> None:
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="mysecrets", description="Сколько тайных подсказок ты уже нашёл")
    async def mysecrets(self, interaction: discord.Interaction) -> None:
        found = await secrets_found(interaction.user.id)
        greetings = await count_user_greetings(interaction.user.id)
        secret_keys = [k for k in found if k != FINAL_UNLOCK_KEY]
        total = len(DM_HINTS)
        lines = [f"Найдено подсказок: **{len(secret_keys)} / {total}**"]
        for key, hint in DM_HINTS.items():
            mark = "✅" if key in found else "❄️"
            label = hint if key in found else "ещё заморожено"
            lines.append(f"{mark} — {label}")
        unlocked = FINAL_UNLOCK_KEY in found
        lines.append("")
        lines.append(
            "🎁 Финальный этап: **доступен**"
            if unlocked
            else "🎁 Финальный этап: пока закрыт — сначала найди подсказку"
        )
        lines.append(f"Поздравлений оформлено: **{greetings}**")
        embed = discord.Embed(
            title="🧊 Разморозка сервера",
            description="\n".join(lines),
            color=0x88C8FF,
        )
        embed.set_footer(text="Не все подсказки видны. Смотри внимательнее.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.hybrid_command(
        name="teaser_board",
        description="[admin] Участники тизера и поздравления",
    )
    @commands.has_permissions(administrator=True)
    async def teaser_board(self, interaction: discord.Interaction) -> None:
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(TeaserEntry.user_discord_id, TeaserEntry.secret_key)
                )
            ).all()
            greetings = (
                await db.execute(
                    select(
                        NewYearGreeting.author_discord_id,
                        NewYearGreeting.delivered_at,
                        NewYearGreeting.deliver_at,
                    )
                )
            ).all()

        by_user: dict[int, set[str]] = {}
        for user_id, key in rows:
            if key == FINAL_UNLOCK_KEY:
                continue
            by_user.setdefault(user_id, set()).add(key)

        greet_counts: dict[int, int] = {}
        for author_id, delivered, deliver_at in greetings:
            greet_counts[author_id] = greet_counts.get(author_id, 0) + 1

        if not by_user and not greet_counts:
            await interaction.response.send_message("Пока пусто.", ephemeral=True)
            return

        lines = []
        all_users = set(by_user) | set(greet_counts)
        ranked = sorted(all_users, key=lambda u: (-len(by_user.get(u, set())), -greet_counts.get(u, 0), u))
        for user_id in ranked[:25]:
            member = interaction.guild.get_member(user_id) if interaction.guild else None
            name = member.display_name if member else f"<@{user_id}>"
            keys = ", ".join(sorted(by_user.get(user_id, set()))) or "—"
            g = greet_counts.get(user_id, 0)
            lines.append(f"**{name}** — секреты: {keys} · поздравлений: {g}")

        embed = discord.Embed(
            title="🧊 Тизер-конкурс",
            description="\n".join(lines),
            color=0x88C8FF,
        )
        embed.set_footer(text="Розыгрыш 3×500₽ — среди тех, кто оформил ≥1 поздравление.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Teaser(bot))
