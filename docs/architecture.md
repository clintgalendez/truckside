# Architecture

Truckside is one Python package that runs as three processes sharing a PostgreSQL database:

| Process | Command | Does |
| --- | --- | --- |
| Web | `truckside serve` | Receives FSM webhooks, serves the capture page and the office, stores uploads |
| Worker | `truckside worker` | Runs the AI step and the sync step from the database queue; any number can run |
| Migrations and seed | `truckside migrate`, `truckside seed` | One-shot, before the others start |

`truckside fsm-sandbox` is a fourth, optional process: a stand-in for the FSM's REST API, used
locally and in tests.

The web process never calls OpenAI or the FSM. Anything slow or unreliable happens in the
worker, so a technician's upload returns as soon as the files are stored.

## Closeout lifecycle

```mermaid
stateDiagram-v2
  [*] --> queued: technician sends voice note and photos
  queued --> processing: worker claims it
  processing --> needs_review: transcript, findings, draft and checks saved
  processing --> queued: transient AI error (retry with backoff)
  processing --> failed: permanent error, or 5 attempts
  needs_review --> approved: office edits and approves
  approved --> syncing: worker claims it
  syncing --> synced: FSM writes done and event sent
  syncing --> approved: transient error (retry with backoff)
  syncing --> failed: rejected, or 5 attempts
  failed --> queued: Retry (processing had failed)
  failed --> approved: Retry sync (approval is kept)
  synced --> [*]
```

- A claim sets a **15-minute lease** and a random **claim token**. If a worker dies, another
  reclaims the closeout once the lease expires. Every write after the claim checks the token, so
  a worker that lost its claim cannot overwrite the new owner's work (ADR 8).
- The processing worker **renews its lease before each AI call** and stops if the claim is gone,
  so a slow closeout is never processed, and paid for, twice.
- **Backoff** is 30 seconds doubling to an hour, for at most five attempts. Times come from the
  database clock.
- `last_error` keeps the latest failure reason, written for the office ("POST
  /work-orders/WO-20417/notes: HTTP 404: Work order not found"), never containing request bodies,
  keys or webhook URLs.

## Integrations

```mermaid
sequenceDiagram
  autonumber
  participant FSM as FSM system
  participant Web as Truckside web
  participant DB as PostgreSQL
  participant Worker as Truckside worker
  participant AI as OpenAI
  participant Hook as n8n / Make / Zapier

  FSM->>Web: POST /webhooks/fsm (FSM-Signature)
  Web->>Web: verify HMAC and timestamp
  Web->>DB: upsert work order unless the stored one is newer
  Note over Web: technician opens the capture link and uploads
  Web->>DB: closeout queued, files on disk
  Worker->>DB: claim (FOR UPDATE SKIP LOCKED)
  Worker->>AI: transcribe voice note
  Worker->>AI: analyse each photo (Structured Outputs)
  Worker->>AI: draft closeout (Structured Outputs)
  Worker->>Worker: check draft against the evidence
  Worker->>DB: needs_review, with warnings
  Note over Web: office reviews, edits, approves
  Worker->>DB: claim approved closeout
  Worker->>FSM: POST note, complete, follow-up (Idempotency-Key)
  Worker->>Hook: POST closeout.synced (Truckside-Signature)
  Worker->>DB: synced
```

| Integration | Direction | Contract | Failure handling |
| --- | --- | --- | --- |
| Work order events | FSM → Truckside | `work_order.assigned`/`updated` JSON, `FSM-Signature: t=…,v1=…` HMAC-SHA256, 5-minute window | 401 on a bad signature; 202 and ignored for unknown event types; older updates never overwrite newer ones (ADR 4) |
| Speech, vision, drafting | Truckside → OpenAI | Official SDK, `store=False`, strict JSON schemas from Pydantic models | Timeouts, 408, 409, 429 and 5xx retry; refusals and invalid output fail with a reason (ADR 6) |
| Closeout sync | Truckside → FSM | `POST /work-orders/{id}/notes`, `/complete`, `/follow-ups`, bearer token, `Idempotency-Key: truckside-closeout-<id>-<step>` | Same retry rules; other 4xx fail with the FSM's message; retries never duplicate writes (ADR 10) |
| Automation events | Truckside → workflow tool | `closeout.synced` JSON with a stable `id`, `Truckside-Signature` HMAC-SHA256 | Part of the sync job, so delivery is at least once; receivers make their actions idempotent on `id` (ADR 11) |

## Data

| Table | Holds |
| --- | --- |
| `work_orders` | The FSM's work orders as last received: customer, site, trade, summary, technician, schedule, and the FSM's own `updated_at` for ordering |
| `closeouts` | One per work order: status, queue fields (attempts, next attempt, lease, claim token, last error), the stored voice note's file name, transcript, AI draft, warnings, the approved version, who approved it and when, when it synced |
| `photos` | Ordered photos for a closeout, with the vision step's finding for each |

The AI draft and the approved version are both kept, so what the model proposed and what a person
approved can always be compared. Uploaded files are stored under random names in `MEDIA_DIR`
and served to signed-in office users only.

## Security

- **Inbound webhooks**: HMAC-SHA256 over the timestamp and raw body, constant-time comparison,
  a 5-minute replay window, a 1 MiB body limit.
- **Capture links**: `HMAC(CAPTURE_LINK_SECRET, work order id)`, compared in constant time. A
  wrong token and a missing work order give the same 404. Uploads are capped per request and
  per file, identified by content rather than name, and photos are decoded, size-checked and
  re-encoded without EXIF data.
- **Office**: one account from configuration, a signed `HttpOnly`, `SameSite=Lax` session
  cookie, an `Origin` check on every form post, and redirects that stay on the site (ADR 9).
- **Headers**: a strict Content Security Policy (no inline script), `nosniff`, `same-origin`
  referrer policy, a Permissions-Policy that allows only this site's own pages to use the microphone and camera,
  and `no-store` on everything but static files.
- **Configuration** is validated at start-up; secrets have minimum lengths and never appear in
  logs or error messages.

## Operations

- `GET /healthz` (process is up) and `GET /readyz` (database reachable) for load balancers and
  Compose health checks.
- Logs are structured (JSON with `LOG_FORMAT=json`), one line per request with a request id and
  the route template rather than the path, so capture tokens are never logged.
- The worker survives database outages, and on SIGTERM stops after the closeout it is working on.
