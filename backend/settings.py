import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _csv_ints(raw: str | None) -> set[int]:
    if not raw:
        return set()
    return {int(part.strip()) for part in raw.split(",") if part.strip()}


@lru_cache
def get_settings() -> "Settings":
    return Settings()


class Settings:
    discord_client_id: str = os.getenv("DISCORD_CLIENT_ID", "")
    discord_client_secret: str = os.getenv("DISCORD_CLIENT_SECRET", "")
    discord_bot_token: str = os.getenv("DISCORD_BOT_TOKEN", "")
    discord_redirect_uri: str = os.getenv(
        "DISCORD_REDIRECT_URI",
        "https://shelter.tedeshi.ru/api/auth/callback",
    )
    guild_id: int = int(os.getenv("GUILD_ID", "1307622842048839731"))
    session_secret: str = os.getenv("SESSION_SECRET", "dev-insecure-change-me")
    cookie_domain: str | None = os.getenv("COOKIE_DOMAIN") or None
    cookie_secure: bool = os.getenv("COOKIE_SECURE", "1") == "1"
    public_origin: str = os.getenv("PUBLIC_ORIGIN", "https://shelter.tedeshi.ru")
    admin_origin: str = os.getenv("ADMIN_ORIGIN", "https://a.shelter.tedeshi.ru")
    discord_invite: str = os.getenv("DISCORD_INVITE", "https://discord.gg/fleer")
    admin_discord_ids: set[int] = _csv_ints(os.getenv("ADMIN_DISCORD_IDS"))
    session_max_age: int = 60 * 60 * 24 * 14
