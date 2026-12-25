"""Generic HMAC-authenticated webhook ingestion."""
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from redis import Redis

from listens_common.config import Settings, get_settings
from listens_common.security import verify_signature
from listens_common.web import get_redis

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
WEBHOOK_STREAM = "jobs:webhooks"


@router.post("/{source}", status_code=status.HTTP_204_NO_CONTENT)
async def receive_webhook(
    source: str, request: Request, signature: str = Header(..., alias="X-Webhook-Signature"),
    r: Redis = Depends(get_redis), settings: Settings = Depends(get_settings),
) -> None:
    if not source.replace("-", "").replace("_", "").isalnum() or len(source) > 64:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid webhook source")
    payload = await request.body()
    if not verify_signature(settings.webhook_secret, payload, signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook signature")
    r.xadd(WEBHOOK_STREAM, {
        "id": uuid.uuid4().hex,
        "source": source,
        "payload": payload.decode("utf-8"),
        "received_at": datetime.now(UTC).isoformat(),
    })
