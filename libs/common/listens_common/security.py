"""Password hashing and JWT helpers."""
import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import bcrypt
import jwt

from .config import Settings

TokenType = Literal["access", "refresh", "reset"]
AUTH_VERSION_KEY = "auth-version:{user_id}"

# bcrypt only reads the first 72 bytes; reject longer passwords instead of silently truncating.
MAX_PASSWORD_BYTES = 72


def sign_payload(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def verify_signature(secret: str, payload: bytes, signature: str) -> bool:
    expected = sign_payload(secret, payload)
    return hmac.compare_digest(expected, signature.strip().lower())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


def create_token(
    settings: Settings, user_id: uuid.UUID, token_type: TokenType, *, auth_version: str | None = None,
) -> tuple[str, str, int]:
    """Return (jwt, jti, ttl_seconds). The jti lets us revoke/rotate refresh tokens."""
    if token_type == "access":
        ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    elif token_type == "refresh":
        ttl = timedelta(days=settings.refresh_token_ttl_days)
    else:
        ttl = timedelta(minutes=settings.password_reset_ttl_minutes)
    now = datetime.now(UTC)
    jti = uuid.uuid4().hex
    payload = {"sub": str(user_id), "type": token_type, "jti": jti, "iat": now, "exp": now + ttl}
    if auth_version is not None:
        payload["auth_version"] = auth_version
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, jti, int(ttl.total_seconds())


def decode_token(settings: Settings, token: str, expected: TokenType) -> dict:
    """Raises jwt.PyJWTError on bad signature/expiry/wrong type."""
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if payload.get("type") != expected:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def ensure_auth_version(r, user_id: uuid.UUID) -> str:
    key = AUTH_VERSION_KEY.format(user_id=user_id)
    version = r.get(key)
    if version is None:
        version = uuid.uuid4().hex
        r.set(key, version, nx=True)
        version = r.get(key)
    return version


def rotate_auth_version(r, user_id: uuid.UUID) -> str:
    version = uuid.uuid4().hex
    r.set(AUTH_VERSION_KEY.format(user_id=user_id), version)
    return version


def access_token_is_current(r, user_id: uuid.UUID, payload: dict) -> bool:
    current = r.get(AUTH_VERSION_KEY.format(user_id=user_id))
    return current is not None and payload.get("auth_version") == current
