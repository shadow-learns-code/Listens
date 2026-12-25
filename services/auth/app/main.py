import asyncio
import hashlib
import html
import logging
import uuid

import jwt
import httpx
import resend
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from resend.exceptions import RateLimitError, ResendError

from listens_common.config import Settings, get_settings
from listens_common.models import User
from listens_common.security import (
    create_token, decode_token, ensure_auth_version, hash_password, rotate_auth_version, verify_password,
)

from .deps import current_user, get_db, get_redis
from .schemas import (
    ForgotPasswordIn, LoginIn, ProfileUpdate, RefreshIn, RegisterIn, ResetPasswordIn, TokenPair, UserOut,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("auth")

app = FastAPI(title="Shadow Listens - Auth", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=False,  # tokens travel in the Authorization header, not cookies
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# Refresh-token design: refresh JWTs are stateful. Each carries a `jti`; the server keeps
# `refresh:<jti> -> user_id` in Redis with a TTL equal to the token lifetime.
#  - refresh  : delete the old jti, issue a new pair (rotation). A replayed old token
#               finds nothing in Redis and is rejected.
#  - logout   : delete the jti -> token is dead immediately, even though the JWT is unexpired.
# Access tokens stay stateless and short-lived (15 min) so other services can verify them
# with just the shared secret, no network call.
_REFRESH_KEY = "refresh:{jti}"
_SESSIONS_KEY = "sessions:{user_id}"  # SET of a user's live refresh jtis - backs "sign out everywhere"
_RESET_KEY = "password-reset:{jti}"


def _request_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(r: Redis, key: str, limit: int, window_seconds: int) -> None:
    count = r.incr(key)
    if count == 1:
        r.expire(key, window_seconds)
    if count > limit:
        ttl = r.ttl(key)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many password reset attempts",
            headers={"Retry-After": str(max(ttl, 1))},
        )


def _email_key(email: str) -> str:
    return hashlib.sha256(email.lower().encode()).hexdigest()


async def _send_reset_email(
    settings: Settings, recipient: str, reset_url: str, jti: str,
) -> None:
    if not settings.resend_api_key:
        log.error("RESEND_API_KEY is not configured; password reset email was not sent")
        return
    resend.api_key = settings.resend_api_key
    params = {
        "from": settings.resend_from_email,
        "to": [recipient],
        "subject": "Reset your Shadow Listens password",
        "html": (
            "<p>We received a request to reset your Shadow Listens password.</p>"
            f'<p><a href="{html.escape(reset_url)}">Reset password</a></p>'
            "<p>This link expires in 30 minutes. If you did not request it, ignore this email.</p>"
        ),
        "text": (
            "We received a request to reset your Shadow Listens password.\n\n"
            f"{reset_url}\n\n"
            "This link expires in 30 minutes. If you did not request it, ignore this email."
        ),
    }
    options = {"idempotency_key": f"password-reset/{jti}"}
    delay = 0.5
    for attempt in range(3):
        try:
            response = await resend.Emails.send_async(params, options)
            log.info("password reset email sent id=%s", response.get("id"))
            return
        except RateLimitError as exc:
            retry_after = exc.headers.get("retry-after") or exc.headers.get("Retry-After")
            if attempt == 2:
                log.error("password reset email rate-limited after 3 attempts: %s", exc.message)
                return
            await asyncio.sleep(float(retry_after) if retry_after else delay)
            delay = min(delay * 2, 4.0)
        except ResendError as exc:
            code = int(exc.code) if str(exc.code).isdigit() else 0
            if code >= 500 and attempt < 2:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 4.0)
            else:
                log.error("password reset email failed: %s", exc.message)
                return
        except httpx.RequestError:
            if attempt == 2:
                log.error("password reset email network failure after 3 attempts", exc_info=True)
                return
            await asyncio.sleep(delay)
            delay = min(delay * 2, 4.0)


def _issue_pair(settings: Settings, r: Redis, user_id: uuid.UUID) -> TokenPair:
    auth_version = ensure_auth_version(r, user_id)
    access, _, access_ttl = create_token(settings, user_id, "access", auth_version=auth_version)
    refresh, jti, refresh_ttl = create_token(settings, user_id, "refresh")
    r.set(_REFRESH_KEY.format(jti=jti), str(user_id), ex=refresh_ttl)
    sessions_key = _SESSIONS_KEY.format(user_id=user_id)
    r.sadd(sessions_key, jti)
    r.expire(sessions_key, refresh_ttl)  # approximate: refreshed on every login, so it tracks the newest session's TTL
    return TokenPair(access_token=access, refresh_token=refresh, expires_in=access_ttl)


def _bad_refresh() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired refresh token")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, db: Session = Depends(get_db)) -> User:
    email = body.email.lower()
    taken = db.scalar(
        select(User).where(or_(func.lower(User.email) == email, func.lower(User.username) == body.username.lower()))
    )
    if taken:
        field = "Email" if taken.email.lower() == email else "Username"
        raise HTTPException(status.HTTP_409_CONFLICT, f"{field} already in use")
    user = User(
        email=email,
        username=body.username,
        password_hash=hash_password(body.password),
        display_name=body.display_name or body.username,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # lost a race with a concurrent registration
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email or username already in use") from None
    log.info("registered user %s", user.id)
    return user


@app.post("/login", response_model=TokenPair)
def login(
    body: LoginIn,
    db: Session = Depends(get_db),
    r: Redis = Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> TokenPair:
    ident = body.identifier.strip().lower()
    user = db.scalar(
        select(User)
        .where(or_(func.lower(User.email) == ident, func.lower(User.username) == ident))
        .with_for_update()
    )
    # Same error for unknown user and wrong password: don't reveal which accounts exist.
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    return _issue_pair(settings, r, user.id)


@app.post("/refresh", response_model=TokenPair)
def refresh(
    body: RefreshIn,
    db: Session = Depends(get_db),
    r: Redis = Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> TokenPair:
    try:
        payload = decode_token(settings, body.refresh_token, "refresh")
        user_id = uuid.UUID(payload["sub"])
        jti = payload["jti"]
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _bad_refresh() from None
    # GETDEL is atomic: of two concurrent refreshes with the same token, only one wins.
    if r.getdel(_REFRESH_KEY.format(jti=jti)) is None:
        raise _bad_refresh()
    r.srem(_SESSIONS_KEY.format(user_id=user_id), jti)
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or not user.is_active:
        raise _bad_refresh()
    return _issue_pair(settings, r, user_id)


@app.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshIn, r: Redis = Depends(get_redis), settings: Settings = Depends(get_settings)) -> None:
    # Idempotent: an invalid/expired token is already logged out, so still 204.
    try:
        payload = decode_token(settings, body.refresh_token, "refresh")
    except jwt.PyJWTError:
        return
    jti = payload.get("jti", "")
    r.delete(_REFRESH_KEY.format(jti=jti))
    r.srem(_SESSIONS_KEY.format(user_id=payload["sub"]), jti)


@app.post("/forgot-password", status_code=status.HTTP_204_NO_CONTENT)
async def forgot_password(
    request: Request, body: ForgotPasswordIn, db: Session = Depends(get_db), r: Redis = Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> None:
    ip = _request_ip(request)
    email_key = _email_key(body.email)
    _check_rate_limit(r, f"rate:forgot:cooldown:ip:{ip}", 1, 90)
    _check_rate_limit(r, f"rate:forgot:cooldown:email:{email_key}", 1, 90)
    _check_rate_limit(r, f"rate:forgot:day:ip:{ip}", 3, 24 * 60 * 60)
    _check_rate_limit(r, f"rate:forgot:day:email:{email_key}", 3, 24 * 60 * 60)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is not None:
        token, jti, ttl = create_token(settings, user.id, "reset")
        r.set(_RESET_KEY.format(jti=jti), str(user.id), ex=ttl)
        reset_url = f"{settings.password_reset_base_url}?token={token}"
        await _send_reset_email(settings, user.email, reset_url, jti)


@app.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(
    request: Request, body: ResetPasswordIn, db: Session = Depends(get_db), r: Redis = Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> None:
    _check_rate_limit(r, f"rate:reset:day:ip:{_request_ip(request)}", 3, 24 * 60 * 60)
    token_key = hashlib.sha256(body.token.encode()).hexdigest()
    _check_rate_limit(r, f"rate:reset:day:token:{token_key}", 3, 24 * 60 * 60)
    try:
        payload = decode_token(settings, body.token, "reset")
        user_id = uuid.UUID(payload["sub"])
        jti = payload["jti"]
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token") from None
    if r.getdel(_RESET_KEY.format(jti=jti)) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token")
    user.password_hash = hash_password(body.password)
    db.add(user)
    db.commit()
    rotate_auth_version(r, user.id)
    sessions_key = _SESSIONS_KEY.format(user_id=user.id)
    jtis = r.smembers(sessions_key)
    if jtis:
        r.delete(*(_REFRESH_KEY.format(jti=item) for item in jtis))
    r.delete(sessions_key)


@app.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> User:
    return user


@app.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    # exclude_unset: only touch fields the client actually sent.
    for field, value in body.model_dump(exclude_unset=True).items():
        if field == "display_name" and value is None:
            continue  # display_name is NOT NULL
        setattr(user, field, value)
    db.add(user)
    db.commit()
    return user


@app.get("/me/sessions")
def session_count(user: User = Depends(current_user), r: Redis = Depends(get_redis)) -> dict:
    # Approximate: the set's TTL tracks the newest login, so a long-idle session may have
    # expired its own refresh key while still lingering in the set - fine for a rough count.
    return {"count": r.scard(_SESSIONS_KEY.format(user_id=user.id))}


@app.post("/me/sessions/revoke-all", status_code=status.HTTP_204_NO_CONTENT)
def revoke_all_sessions(user: User = Depends(current_user), r: Redis = Depends(get_redis)) -> None:
    """Signs this account out everywhere, including the device that called this - every
    refresh token (this one too) stops working, so every signed-in browser/app needs to log
    back in. There's no partial "all *other* devices" here: this endpoint has no way to tell
    which jti belongs to the caller's own session (only the access token is presented, not the
    refresh token), so revoking everything is the honest, unambiguous behavior."""
    sessions_key = _SESSIONS_KEY.format(user_id=user.id)
    jtis = r.smembers(sessions_key)
    if jtis:
        r.delete(*(_REFRESH_KEY.format(jti=jti) for jti in jtis))
    r.delete(sessions_key)
