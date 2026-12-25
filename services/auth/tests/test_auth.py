import time
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import jwt

from listens_common.config import get_settings
from tests.conftest import USER


def auth(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_register_normalises_email_and_hides_hash(client):
    r = client.post("/register", json=USER)
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "ada@example.com"
    assert body["display_name"] == "ada_l"
    assert "password" not in body and "password_hash" not in body


def test_register_duplicates_conflict_case_insensitively(client, registered):
    r = client.post("/register", json={**USER, "username": "other", "email": "ADA@example.com"})
    assert r.status_code == 409
    r = client.post("/register", json={**USER, "email": "new@example.com", "username": "ADA_L"})
    assert r.status_code == 409


def test_register_validation(client):
    assert client.post("/register", json={**USER, "password": "short"}).status_code == 422
    assert client.post("/register", json={**USER, "password": "x" * 73}).status_code == 422
    assert client.post("/register", json={**USER, "username": "a b"}).status_code == 422
    assert client.post("/register", json={**USER, "email": "nope"}).status_code == 422


def test_login_by_username_and_email(client, registered):
    for ident in ("ada_l", "ada@example.com", "ADA@EXAMPLE.COM"):
        r = client.post("/login", json={"identifier": ident, "password": USER["password"]})
        assert r.status_code == 200, ident
        assert r.json()["token_type"] == "bearer"


def test_login_failures_are_indistinguishable(client, registered):
    wrong_pw = client.post("/login", json={"identifier": "ada_l", "password": "nope-nope-nope"})
    no_user = client.post("/login", json={"identifier": "ghost", "password": "nope-nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


def test_me_requires_valid_access_token(client, tokens):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    # a refresh token must not work as an access token
    bad = {"Authorization": f"Bearer {tokens['refresh_token']}"}
    assert client.get("/me", headers=bad).status_code == 401
    r = client.get("/me", headers=auth(tokens))
    assert r.status_code == 200 and r.json()["username"] == "ada_l"


def test_expired_access_token_rejected(client, tokens):
    s = get_settings()
    payload = jwt.decode(tokens["access_token"], s.jwt_secret, algorithms=["HS256"])
    payload["exp"] = int(time.time()) - 10
    expired = jwt.encode(payload, s.jwt_secret, algorithm="HS256")
    assert client.get("/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_update_profile(client, tokens):
    r = client.patch("/me", json={"bio": "hello", "display_name": "Ada"}, headers=auth(tokens))
    assert r.status_code == 200
    assert r.json()["bio"] == "hello" and r.json()["display_name"] == "Ada"
    # partial update leaves other fields alone
    r = client.patch("/me", json={"bio": None}, headers=auth(tokens))
    assert r.json()["bio"] is None and r.json()["display_name"] == "Ada"
    assert client.patch("/me", json={"display_name": ""}, headers=auth(tokens)).status_code == 422


def test_refresh_rotates_and_old_token_is_dead(client, tokens):
    r = client.post("/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200
    new = r.json()
    assert new["refresh_token"] != tokens["refresh_token"]
    # replaying the old refresh token fails
    assert client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    # the new one works, and the new access token is valid
    assert client.get("/me", headers=auth(new)).status_code == 200
    assert client.post("/refresh", json={"refresh_token": new["refresh_token"]}).status_code == 200


def test_refresh_rejects_access_token_and_garbage(client, tokens):
    assert client.post("/refresh", json={"refresh_token": tokens["access_token"]}).status_code == 401
    assert client.post("/refresh", json={"refresh_token": "garbage"}).status_code == 401


def test_logout_revokes_refresh_token_and_is_idempotent(client, tokens):
    assert client.post("/logout", json={"refresh_token": tokens["refresh_token"]}).status_code == 204
    assert client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    assert client.post("/logout", json={"refresh_token": tokens["refresh_token"]}).status_code == 204
    assert client.post("/logout", json={"refresh_token": "garbage"}).status_code == 204


def test_refresh_tokens_have_ttl_in_redis(client, tokens):
    keys = client.redis.keys("refresh:*")
    assert len(keys) == 1
    assert 0 < client.redis.ttl(keys[0]) <= 7 * 86400


def test_session_count_tracks_logins_and_refresh_rotation(client, tokens):
    assert client.get("/me/sessions", headers=auth(tokens)).json()["count"] == 1
    new = client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).json()
    # rotation replaces the old jti in the set, not adds to it
    assert client.get("/me/sessions", headers=auth(new)).json()["count"] == 1
    r2 = client.post("/login", json={"identifier": "ada_l", "password": USER["password"]})
    assert client.get("/me/sessions", headers=auth(r2.json())).json()["count"] == 2


def test_revoke_all_sessions_kills_every_refresh_token_including_the_caller(client, tokens):
    second = client.post("/login", json={"identifier": "ada_l", "password": USER["password"]}).json()
    assert client.post("/me/sessions/revoke-all", headers=auth(tokens)).status_code == 204
    assert client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    assert client.post("/refresh", json={"refresh_token": second["refresh_token"]}).status_code == 401
    assert client.get("/me/sessions", headers=auth(tokens)).json()["count"] == 0


def test_sessions_endpoints_require_auth(client):
    assert client.get("/me/sessions").status_code == 401
    assert client.post("/me/sessions/revoke-all").status_code == 401


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_password_reset_link_is_single_use_and_revokes_sessions(client, registered, tokens):
    settings = get_settings()
    settings.resend_api_key = "test-key"
    calls = []

    async def send(params, options):
        calls.append((params, options))
        return {"id": "test-email"}

    with patch("app.main.resend.Emails.send_async", new=send):
        assert client.post("/forgot-password", json={"email": USER["email"]}).status_code == 204
    assert len(calls) == 1
    params, options = calls[0]
    reset_url = re.search(r'href="([^"]+)"', params["html"]).group(1)
    assert options["idempotency_key"].startswith("password-reset/")
    token = parse_qs(urlparse(reset_url).query)["token"][0]
    assert client.post("/reset-password", json={"token": token, "password": "new password"}).status_code == 204
    assert client.post("/reset-password", json={"token": token, "password": "another password"}).status_code == 400
    assert client.post("/login", json={"identifier": USER["username"], "password": USER["password"]}).status_code == 401
    assert client.post("/login", json={"identifier": USER["username"], "password": "new password"}).status_code == 200
    assert client.get("/me", headers=auth(tokens)).status_code == 401
    assert client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_forgot_password_does_not_reveal_unknown_email(client):
    calls = []

    async def send(*_args):
        calls.append(True)

    with patch("app.main.resend.Emails.send_async", new=send):
        assert client.post("/forgot-password", json={"email": "ghost@example.com"}).status_code == 204
    assert calls == []


def test_password_reset_is_rate_limited(client):
    for _ in range(3):
        assert client.post("/reset-password", json={"token": "bad", "password": "new password"}).status_code == 400
    response = client.post("/reset-password", json={"token": "bad", "password": "new password"})
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_forgot_password_is_rate_limited(client):
    assert client.post("/forgot-password", json={"email": "ghost@example.com"}).status_code == 204
    assert client.post("/forgot-password", json={"email": "ghost@example.com"}).status_code == 429
    for key in client.redis.keys("rate:forgot:cooldown:*"):
        client.redis.delete(key)
    assert client.post("/forgot-password", json={"email": "ghost@example.com"}).status_code == 204
    for key in client.redis.keys("rate:forgot:cooldown:*"):
        client.redis.delete(key)
    assert client.post("/forgot-password", json={"email": "ghost@example.com"}).status_code == 204
    for key in client.redis.keys("rate:forgot:cooldown:*"):
        client.redis.delete(key)
    response = client.post("/forgot-password", json={"email": "ghost@example.com"})
    assert response.status_code == 429
