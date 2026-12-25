import uuid

import fakeredis

from listens_common.config import get_settings
from listens_common.security import (
    access_token_is_current,
    create_token,
    decode_token,
    ensure_auth_version,
    rotate_auth_version,
)
from listens_common.web import current_user_id


def test_auth_version_revokes_pre_reset_access_tokens():
    r = fakeredis.FakeRedis(decode_responses=True)
    settings = get_settings()
    user_id = uuid.uuid4()
    old_version = ensure_auth_version(r, user_id)
    old_token, _, _ = create_token(settings, user_id, "access", auth_version=old_version)
    old_payload = decode_token(settings, old_token, "access")
    assert access_token_is_current(r, user_id, old_payload)

    new_version = rotate_auth_version(r, user_id)
    assert new_version != old_version
    assert not access_token_is_current(r, user_id, old_payload)

    new_token, _, _ = create_token(settings, user_id, "access", auth_version=new_version)
    assert access_token_is_current(r, user_id, decode_token(settings, new_token, "access"))


def test_shared_web_dependency_imports():
    assert callable(current_user_id)
