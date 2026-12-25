# Threat model: Shadow Listens
<!-- threat-model-format: 1 -->

## System
Shadow Listens is a self-hosted or free-tier music streaming portfolio application.
The Next.js frontend, nginx/Cloudflare gateway, FastAPI services, Postgres, Redis,
Backblaze B2 storage, background workers, and CI/CD workflows ship from this repository.
Tests, fixtures, scripts, and local development configuration do not ship as the web app.

## Principals
- P1 unauthenticated web caller: controls registration/login/reset inputs and public URLs.
  Trusted for nothing.
- P2 authenticated listener: controls bearer tokens, playlist/like/follow/event inputs, and
  requested track identifiers. Trusted for their own account and public library access.
- P3 authenticated uploader: controls audio files, filenames, tags, rights confirmations,
  multipart upload parts, and track metadata. Trusted for creating only their own uploads.
- P4 signed webhook sender: controls webhook payloads and the `X-Webhook-Signature` header.
  Trusted only when the HMAC is valid.
- P5 operator: controls deployment configuration, CI/CD secrets, Kubernetes secrets,
  database/Redis access, and scheduled jobs. Trusted for all platform administration.

## Assets
- A1 account credentials and session tokens: account takeover, unauthorized profile changes,
  or revocation bypass.
- A2 private music objects and signed stream URLs: unauthorized playback or storage access.
- A3 user library state: cross-user playlist, like, follow, upload, or analytics modification.
- A4 deployment secrets and source: database, Redis, B2, JWT, stream-signing, webhook,
  and reset-link credentials.
- A5 queued work and event history: forged, dropped, replayed, or unauthorized processing.

## Wanted
- W1 account takeover through authentication, refresh rotation, password reset, or session
  revocation. Where: S1, S2. Why: credential and session flaws can expose every user asset.
- W2 cross-user reads or writes to playlists, uploads, profile data, likes, follows, or
  analytics. Where: S2. Why: the application is multi-user and must enforce object ownership.
- W3 unauthorized access to private audio, covers, or signed stream URLs. Where: S3.
  Why: storage buckets are private and URL signing is the playback boundary.
- W4 malicious upload or multipart session manipulation that writes another user's object,
  bypasses rights checks, or consumes storage. Where: S4. Why: uploads are user-controlled.
- W5 forged webhook or queue work that changes application state. Where: S5, S6.
  Why: external integration and worker inputs are lower-trust.
- W6 secret disclosure or unsafe CI/CD deployment behavior. Where: S7. Why: secrets control
  database, storage, and signing authority.

## Validation
- V1 A finding names the lower-trust principal, accepted input, crossed boundary, affected
  principal/resource, and concrete security result.
- V2 Authentication findings show the exact token/session state accepted or rejected.
- V3 Authorization findings use two dummy principals and show a cross-user read/write.
- V4 Upload findings show the exact file, part, or session state that bypasses a control.
- V5 Signing findings show a forged or expired token and the operation it reaches.
- V6 Deployment findings identify the repository control or missing deployment fact that
  makes the result reachable.

## Surfaces
### S1 Authentication and password reset
- paths: `services/auth/app/*.py`, `libs/common/listens_common/security.py`,
  `frontend/src/components/AuthForm.tsx`,
  `frontend/src/components/PasswordResetForms.tsx`
- reached by: P1, P2
- input: email, username, password, identifier, access/refresh/reset JWTs, session state
- invariants:
  - I1 Registration and login validate the supplied identifier/password before issuing
    tokens. Enforced: `services/auth/app/main.py` `register`, `login`.
  - I2 Refresh tokens are stateful, one-time-use, and rotated atomically.
    Enforced: `services/auth/app/main.py` `refresh`.
  - I3 Reset tokens are short-lived, Redis-backed, and consumed once.
    Enforced: `services/auth/app/main.py` `forgot_password`, `reset_password`.
  - I4 Password reset revokes existing refresh sessions.
    Enforced: `services/auth/app/main.py` `reset_password`.
- sinks: account creation, password hashing, JWT issuance, Redis session keys, password update

### S2 Catalogue APIs and user-owned state
- paths: `services/catalogue/app/*.py`, `libs/common/listens_common/web.py`,
  `frontend/src/app/(app)/**/*.tsx`, `frontend/src/components/*.tsx`,
  `frontend/src/lib/api.ts`
- reached by: P1, P2, P3
- input: bearer access JWT, UUIDs, playlist fields, track IDs, event fields, search text,
  upload metadata, and profile fields
- invariants:
  - I5 Protected handlers derive identity from a valid access JWT, not a caller-supplied
    user ID. Enforced: `libs/common/listens_common/web.py` `current_user_id`.
  - I6 Playlist visibility/editability is checked before reads and mutations.
    Enforced: `services/catalogue/app/library.py` `_get_visible_playlist`,
    `_get_editable_playlist`.
  - I7 Track/profile mutations use the authenticated principal and database ownership.
    Enforced: `services/catalogue/app/main.py`, `services/auth/app/main.py` `update_me`.
  - I8 Event ingestion is authenticated and validates event type/field bounds.
    Enforced: `services/catalogue/app/events.py` `ClientEventIn`, `record_event`.
- sinks: Postgres writes, Redis queue writes, object-storage callbacks, response serialization

### S3 Signed streaming and private objects
- paths: `services/stream/app/*.py`, `libs/common/listens_common/signing.py`,
  `libs/common/listens_common/storage.py`, `cdn/src/*.ts`,
  `frontend/src/lib/stream.ts`
- reached by: P1, P2
- input: track IDs, signed URL tokens, HLS paths, range headers, cover tokens
- invariants:
  - I9 Stream URLs require a valid access JWT and a ready track.
    Enforced: `services/stream/app/main.py` `stream_url`.
  - I10 HLS/cover tokens are HMAC-checked, kind-specific, and expired when their TTL passes.
    Enforced: `libs/common/listens_common/signing.py` `verify_token`.
  - I11 HLS object paths are whitelisted to exact worker-produced shapes.
    Enforced: `services/stream/app/main.py` `HLS_PATH`, `hls`.
  - I12 Private storage credentials stay server-side and object access is server-mediated.
    Enforced: `libs/common/listens_common/storage.py` `get_s3`.
- sinks: Backblaze B2 reads, range responses, CDN cache, signed URL issuance

### S4 Upload and transcode pipeline
- paths: `services/catalogue/app/uploads.py`, `services/catalogue/app/ingest.py`,
  `services/catalogue/app/main.py`, `services/worker/app/*.py`,
  `libs/common/listens_common/dedupe.py`, `frontend/src/store/uploads.ts`
- reached by: P2, P3
- input: filename, size, rights confirmation, metadata, file parts, SHA-256,
  multipart upload IDs, track IDs
- invariants:
  - I13 Upload sessions belong to one authenticated user and are loaded with that identity.
    Enforced: `services/catalogue/app/uploads.py` `_load`.
  - I14 Upload size, extension, and part length are bounded before storage writes.
    Enforced: `services/catalogue/app/uploads.py` `start`, `put_part`.
  - I15 Repeated or untrusted files are checked before a library row or storage object is
    committed. Enforced: `services/catalogue/app/ingest.py` `inspect`, `commit_track`.
  - I16 Worker claims are atomic and duplicate delivery is harmless.
    Enforced: `services/worker/app/jobs.py` `process_track`.
- sinks: multipart B2 writes, database track rows, Redis transcode stream, FFmpeg processing

### S5 Webhooks and external integrations
- paths: `services/catalogue/app/webhooks.py`, `services/catalogue/app/events.py`
- reached by: P4, P1
- input: webhook source, raw body, HMAC signature, event fields
- invariants:
  - I17 Webhook payloads require a valid HMAC over the exact raw body.
    Enforced: `services/catalogue/app/webhooks.py` `receive_webhook`.
  - I18 Webhook source names are bounded and sanitized.
    Enforced: `services/catalogue/app/webhooks.py` `receive_webhook`.
- sinks: Redis webhook stream, analytics/event streams

### S6 Background consumers and scheduled work
- paths: `services/events/app/*.py`, `services/worker/app/*.py`,
  `services/recommender/app/*.py`, `.github/workflows/*.yml`
- reached by: P5, scheduled triggers, Redis queue messages
- input: Redis stream fields, database rows, scheduled tick requests, worker/consumer IDs
- invariants:
  - I19 Stream messages are acknowledged only after the intended database/storage operation.
    Enforced: `services/events/app/consumer.py`, `services/worker/app/jobs.py`.
  - I20 Failed messages are retried with bounded attempts and moved to a dead-letter stream.
    Enforced: `services/events/app/consumer.py`, `services/worker/app/jobs.py`.
  - I21 Scheduled training is serialized by a Redis distributed lock.
    Enforced: `services/recommender/app/main.py` `run_forever`.
- sinks: Postgres writes, object deletion, Redis ACK/DLQ, model/vector writes

### S7 Deployment, secrets, and CI/CD
- paths: `docker-compose.yml`, `render.yaml`, `k8s/*.yaml`, `.github/workflows/*.yml`,
  `.env.example`, `gateway/nginx.conf`, `cloudflare-worker.js`
- reached by: P5
- input: environment variables, Kubernetes secrets, CI/CD secrets, proxy configuration,
  GitHub Actions triggers
- invariants:
  - I22 Secrets are injected from environment/secret stores, not frontend code.
    Enforced: `docker-compose.yml`, `k8s/*.yaml`, `.github/workflows/*.yml`.
  - I23 CI/CD applies only from the reviewed main branch or explicit workflow dispatch.
    Enforced: `.github/workflows/ci.yml`, `.github/workflows/cd.yml`.
- sinks: container builds, Kubernetes apply, deployment rollout, external service configuration

## Global invariants
- G1 Authentication and authorization decisions are made server-side; browser state never
  grants authority. Enforced: `services/auth/app/deps.py` `current_user`,
  `libs/common/listens_common/web.py` `current_user_id`.
- G2 Secrets and storage credentials never enter browser bundles or `NEXT_PUBLIC_*` variables.
  Enforced: `frontend/next.config.mjs`, `frontend/src/**/*.ts`, `frontend/src/**/*.tsx`.
- G3 Public API paths are routed through the gateway and do not expose internal service ports.
  Enforced: `gateway/nginx.conf`, `docker-compose.yml`.
