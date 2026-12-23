from __future__ import annotations

import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from backend.session import (
    COOKIE_NAME,
    dump_session,
    dump_state,
    load_session,
    load_state,
)
from backend.settings import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])

DISCORD_AUTHORIZE = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN = "https://discord.com/api/oauth2/token"
DISCORD_API = "https://discord.com/api/v10"

ALLOWED_RETURN_HOSTS = {
    "shelter.tedeshi.ru",
    "a.shelter.tedeshi.ru",
    "localhost",
    "127.0.0.1",
}


def _safe_next(next_url: str | None) -> str:
    settings = get_settings()
    if not next_url:
        return settings.public_origin + "/"
    if next_url.startswith("/") and not next_url.startswith("//"):
        return settings.public_origin.rstrip("/") + next_url
    from urllib.parse import urlparse

    parsed = urlparse(next_url)
    if parsed.scheme in ("http", "https") and parsed.hostname in ALLOWED_RETURN_HOSTS:
        return next_url
    return settings.public_origin + "/"


def _avatar_url(user: dict) -> str:
    uid = user.get("id", "0")
    avatar = user.get("avatar")
    if avatar:
        return f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=128"
    index = (int(uid) >> 22) % 6 if str(uid).isdigit() else 0
    return f"https://cdn.discordapp.com/embed/avatars/{index}.png"


def session_user(request: Request) -> dict | None:
    return load_session(request.cookies.get(COOKIE_NAME))


def require_user(request: Request) -> dict:
    user = session_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Не авторизован")
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Нужны права администратора")
    return user


async def _fetch_guild_member(user_id: int) -> dict | None:
    settings = get_settings()
    if not settings.discord_bot_token:
        return None
    url = f"{DISCORD_API}/guilds/{settings.guild_id}/members/{user_id}"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            url,
            headers={"Authorization": f"Bot {settings.discord_bot_token}"},
        )
    if resp.status_code != 200:
        return None
    return resp.json()


async def _fetch_user_guilds(access_token: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            f"{DISCORD_API}/users/@me/guilds",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code != 200:
        return []
    return resp.json()


async def _is_guild_admin(user_id: int, access_token: str) -> bool:
    settings = get_settings()
    if user_id in settings.admin_discord_ids:
        return True
    ADMINISTRATOR = 0x8
    for guild in await _fetch_user_guilds(access_token):
        if int(guild["id"]) == settings.guild_id:
            return bool(int(guild.get("permissions", 0)) & ADMINISTRATOR)
    return False


async def _is_guild_member(user_id: int, access_token: str) -> bool:
    settings = get_settings()
    if not settings.guild_id:
        return True
    member = await _fetch_guild_member(user_id)
    if member is not None:
        return True
    for guild in await _fetch_user_guilds(access_token):
        if int(guild["id"]) == settings.guild_id:
            return True
    return False


@router.get("/login")
async def login(next: str | None = None):
    settings = get_settings()
    if not settings.discord_client_id:
        raise HTTPException(status_code=500, detail="DISCORD_CLIENT_ID не настроен")

    state = dump_state(
        {"next": _safe_next(next), "nonce": secrets.token_urlsafe(8)}
    )
    params = {
        "client_id": settings.discord_client_id,
        "redirect_uri": settings.discord_redirect_uri,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
        "prompt": "consent",
    }
    return RedirectResponse(f"{DISCORD_AUTHORIZE}?{urlencode(params)}")


@router.get("/callback")
async def callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    settings = get_settings()
    if error or not code:
        return RedirectResponse(f"{settings.public_origin}/?auth_error=discord")

    state_data = load_state(state) or {}
    next_url = _safe_next(state_data.get("next"))

    async with httpx.AsyncClient(timeout=20) as client:
        token_resp = await client.post(
            DISCORD_TOKEN,
            data={
                "client_id": settings.discord_client_id,
                "client_secret": settings.discord_client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.discord_redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if token_resp.status_code != 200:
            return RedirectResponse(f"{settings.public_origin}/?auth_error=token")
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not access_token:
            return RedirectResponse(f"{settings.public_origin}/?auth_error=token")

        user_resp = await client.get(
            f"{DISCORD_API}/users/@me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if user_resp.status_code != 200:
            return RedirectResponse(f"{settings.public_origin}/?auth_error=user")
        user = user_resp.json()

    user_id = int(user["id"])
    is_admin = await _is_guild_admin(user_id, access_token)
    is_member = await _is_guild_member(user_id, access_token)

    if not is_member and not is_admin:
        return RedirectResponse(f"{settings.public_origin}/?auth_error=not_member")

    payload = {
        "id": user_id,
        "username": user.get("username", str(user_id)),
        "global_name": user.get("global_name"),
        "avatar_url": _avatar_url(user),
        "is_admin": is_admin,
        "is_member": is_member or is_admin,
    }

    response = RedirectResponse(next_url)
    response.set_cookie(
        COOKIE_NAME,
        dump_session(payload),
        max_age=settings.session_max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        domain=settings.cookie_domain,
        path="/",
    )
    return response


@router.post("/logout")
async def logout():
    settings = get_settings()
    response = RedirectResponse(settings.public_origin + "/", status_code=303)
    response.delete_cookie(
        COOKIE_NAME,
        domain=settings.cookie_domain,
        path="/",
    )
    return response


@router.get("/me")
async def me(user: dict = Depends(require_user)):
    return user
