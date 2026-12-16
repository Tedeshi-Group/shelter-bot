import logging
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from sqlalchemy import func, select

from database import AsyncSessionLocal
from models import User, VoiceSession

load_dotenv()


def run_migrations():
    """Apply pending database migrations on startup."""
    try:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0:
            if result.stdout.strip():
                logging.info("Alembic migrations applied: %s", result.stdout.strip())
        else:
            logging.error("Alembic migration failed: %s", result.stderr)
    except Exception:
        logging.error("Failed to run migrations:\n%s", traceback.format_exc())

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] [%(levelname)-8s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
)

TOKEN = os.getenv('DISCORD_TOKEN')
GUILD_ID = int(os.getenv('GUILD_ID', '1307622842048839731'))

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.members = True

bot = commands.Bot(command_prefix='!', intents=intents)


@bot.event
async def setup_hook():
    """Load cogs before on_ready fires."""
    run_migrations()

    # Load cogs
    for ext in ["cogs.voice_channels", "cogs.moderation", "cogs.roles", "cogs.economy", "cogs.admin", "cogs.teaser"]:
        try:
            await bot.load_extension(ext)
            logging.info("Loaded cog: %s", ext)
        except Exception:
            logging.error("Ошибка загрузки кога %s:\n%s", ext, traceback.format_exc())


@tasks.loop(minutes=10)
async def refresh_sessions():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with AsyncSessionLocal() as db:
        open_sessions = (await db.execute(
            select(VoiceSession).where(VoiceSession.left_at.is_(None))
        )).scalars().all()

        still_in_voice = {}
        for guild in bot.guilds:
            for voice_channel in guild.voice_channels:
                for member in voice_channel.members:
                    if not member.bot:
                        still_in_voice[member.id] = voice_channel.id

        closed = []
        for session in open_sessions:
            session.left_at = now
            session.duration_seconds = int((now - session.joined_at).total_seconds())
            closed.append((session.id, session.user_discord_id, session.duration_seconds))

            if session.user_discord_id in still_in_voice:
                new_session = VoiceSession(
                    user_discord_id=session.user_discord_id,
                    channel_id=still_in_voice[session.user_discord_id],
                    joined_at=now,
                )
                db.add(new_session)

        await db.commit()

    from cogs.economy import on_voice_session_closed
    for session_id, user_discord_id, duration_seconds in closed:
        await on_voice_session_closed(session_id, user_discord_id, duration_seconds)


@refresh_sessions.before_loop
async def before_refresh_sessions():
    await bot.wait_until_ready()


@bot.event
async def on_ready():
    guild = discord.Object(id=GUILD_ID)
    bot.tree.copy_global_to(guild=guild)
    await bot.tree.sync(guild=guild)

    voice_cog = bot.get_cog("VoiceChannels")
    if voice_cog:
        await voice_cog._ensure_new_voice_exists()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with AsyncSessionLocal() as db:
        for g in bot.guilds:
            for voice_channel in g.voice_channels:
                for member in voice_channel.members:
                    if member.bot:
                        continue
                    user = (await db.execute(
                        select(User).where(User.discord_id == member.id)
                    )).scalar_one_or_none()
                    if user is None:
                        user = User(discord_id=member.id, username=member.name)
                        db.add(user)
                    exists = (await db.execute(
                        select(VoiceSession)
                        .where(VoiceSession.user_discord_id == member.id)
                        .where(VoiceSession.left_at.is_(None))
                    )).scalars().first()
                    if not exists:
                        db.add(VoiceSession(
                            user_discord_id=member.id,
                            channel_id=voice_channel.id,
                            joined_at=now,
                        ))
        await db.commit()

    refresh_sessions.start()
    print(f'Бот {bot.user} запущен и готов к работе!')


@bot.command(name='ping')
async def ping(ctx):
    await ctx.send('Pong!')


@bot.tree.command(name='stats', description='Показать суммарное время в голосовых каналах')
async def stats(interaction: discord.Interaction):
    async with AsyncSessionLocal() as db:
        results = (await db.execute(
            select(
                User.discord_id,
                User.username,
                func.coalesce(func.sum(VoiceSession.duration_seconds), 0).label('total_seconds'),
            )
            .join(VoiceSession, User.discord_id == VoiceSession.user_discord_id)
            .where(VoiceSession.duration_seconds.isnot(None))
            .group_by(User.discord_id)
            .order_by(func.sum(VoiceSession.duration_seconds).desc())
        )).all()

        if not results:
            await interaction.response.send_message('Пока нет данных о голосовой активности.')
            return

        lines = ['**Статистика по голосовым каналам:**\n']
        for i, (discord_id, username, total_seconds) in enumerate(results, 1):
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            lines.append(f'{i}. **{username}** — {hours}ч {minutes}м')

        await interaction.response.send_message('\n'.join(lines))



@bot.tree.command(name='monthly', description='Показать статистику за месяц')
@app_commands.describe(month='Месяц в формате YYYY-MM (по умолчанию текущий)')
async def monthly(interaction: discord.Interaction, month: str | None = None):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    
    if month:
        try:
            year, mon = map(int, month.split('-'))
            if not (1 <= mon <= 12):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                'Неверный формат месяца. Используйте YYYY-MM (например, 2026-07).',
                ephemeral=True
            )
            return
    else:
        year = now.year
        mon = now.month
    
    month_start = datetime(year, mon, 1, tzinfo=timezone.utc).replace(tzinfo=None)
    if mon == 12:
        month_end = datetime(year + 1, 1, 1, tzinfo=timezone.utc).replace(tzinfo=None)
    else:
        month_end = datetime(year, mon + 1, 1, tzinfo=timezone.utc).replace(tzinfo=None)

    async with AsyncSessionLocal() as db:
        results = (await db.execute(
            select(
                User.discord_id,
                User.username,
                func.coalesce(func.sum(VoiceSession.duration_seconds), 0).label('total_seconds'),
            )
            .join(VoiceSession, User.discord_id == VoiceSession.user_discord_id)
            .where(VoiceSession.joined_at >= month_start)
            .where(VoiceSession.joined_at < month_end)
            .where(VoiceSession.duration_seconds.isnot(None))
            .group_by(User.discord_id)
            .order_by(func.sum(VoiceSession.duration_seconds).desc())
        )).all()

        if not results:
            await interaction.response.send_message(
                f'Нет данных за {mon:02d}.{year}.',
                ephemeral=True
            )
            return

        month_names = {
            1: 'Январь', 2: 'Февраль', 3: 'Март', 4: 'Апрель',
            5: 'Май', 6: 'Июнь', 7: 'Июль', 8: 'Август',
            9: 'Сентябрь', 10: 'Октябрь', 11: 'Ноябрь', 12: 'Декабрь'
        }
        
        lines = [f'**Статистика за {month_names[mon]} {year}:**\n']
        for i, (discord_id, username, total_seconds) in enumerate(results, 1):
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            lines.append(f'{i}. **{username}** — {hours}ч {minutes}м')

        await interaction.response.send_message('\n'.join(lines), ephemeral=True)


@bot.tree.command(name='avatar', description='Показать аватар пользователя (только админы)')
@app_commands.describe(member='Участник сервера')
async def avatar(interaction: discord.Interaction, member: discord.Member):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message('Только администраторы могут использовать эту команду.', ephemeral=True)
        return

    color = member.accent_color or discord.Color.greyple()

    # display_avatar учитывает серверную аватарку; avatar — глобальный fallback
    has_guild_avatar = member.display_avatar.url != member.avatar.url

    if has_guild_avatar:
        global_url = member.avatar.with_size(512).url
        guild_url = member.display_avatar.with_size(512).url

        embed = discord.Embed(
            title=f'Аватарки — {member.display_name}',
            color=color,
        )
        embed.set_image(url=global_url)
        embed.add_field(name='Основной аватар', value=f'[Ссылка]({global_url})', inline=True)
        embed.add_field(name='Аватар сервера', value=f'[Ссылка]({guild_url})', inline=True)

        embed2 = discord.Embed(color=color)
        embed2.set_image(url=guild_url)
        embed2.set_footer(text='Аватар сервера')

        await interaction.response.send_message(embeds=[embed, embed2])
    else:
        avatar_url = member.avatar.with_size(512).url
        embed = discord.Embed(
            title=f'Аватар — {member.display_name}',
            color=color,
        )
        embed.set_image(url=avatar_url)
        embed.set_footer(text='Основной аватар')
        await interaction.response.send_message(embed=embed)


bot.run(TOKEN)
