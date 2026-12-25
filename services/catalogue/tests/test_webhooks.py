from listens_common.config import get_settings
from listens_common.security import sign_payload


def test_webhook_requires_valid_hmac(env):
    payload = b'{"event":"ready"}'
    r = env.client.post("/webhooks/provider", content=payload, headers={"X-Webhook-Signature": "bad"})
    assert r.status_code == 401
    assert env.redis.xrange("jobs:webhooks") == []


def test_valid_webhook_is_queued(env):
    payload = b'{"event":"ready"}'
    signature = sign_payload(get_settings().webhook_secret, payload)
    r = env.client.post(
        "/webhooks/provider", content=payload, headers={"X-Webhook-Signature": signature},
    )
    assert r.status_code == 204
    fields = env.redis.xrange("jobs:webhooks")[0][1]
    assert fields["source"] == "provider" and fields["payload"] == payload.decode()
