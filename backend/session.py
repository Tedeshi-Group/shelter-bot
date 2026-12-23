from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from backend.settings import get_settings

COOKIE_NAME = "shelter_session"
_STATE_SALT = "shelter-oauth-state"
_SESSION_SALT = "shelter-session"


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret, salt=salt)


def dump_session(data: dict) -> str:
    return _serializer(_SESSION_SALT).dumps(data)


def load_session(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        data = _serializer(_SESSION_SALT).loads(
            token, max_age=get_settings().session_max_age
        )
    except (BadSignature, SignatureExpired):
        return None
    return data if isinstance(data, dict) else None


def dump_state(data: dict) -> str:
    return _serializer(_STATE_SALT).dumps(data)


def load_state(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        data = _serializer(_STATE_SALT).loads(token, max_age=600)
    except (BadSignature, SignatureExpired):
        return None
    return data if isinstance(data, dict) else None
