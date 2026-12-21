# 10. Field service sync contract

- Status: Accepted
- Date: 2026-12-21

## Context

Approved closeouts must reach the field service management (FSM) system, which is the system of
record for jobs, equipment and invoicing. Real FSM and CRM products each have their own APIs,
and their sandboxes need accounts (ADR 2). Network calls fail part-way: a timeout after the
server has applied a write is indistinguishable from one before it, so a naive retry can add a
second note or a duplicate follow-up job.

## Decision

- **A small, documented REST contract** that real FSMs map onto easily:
  `POST /work-orders/{id}/notes`, `POST /work-orders/{id}/complete` (summary, work performed,
  parts, equipment) and `POST /work-orders/{id}/follow-ups` (reason, urgency), with a bearer
  token. `FieldServiceClient` is the only code that knows it, so adapting to a vendor means
  changing one class and the webhook payload model.
- **Idempotency keys** on every write: `truckside-closeout-<id>-<step>`. Retrying a whole sync
  (after a timeout, a crash, or a person pressing Retry) re-sends the same keys and the FSM
  returns its stored reply instead of acting twice. The keys are derived from data, not stored.
- **Sync runs in the worker** (ADR 8) as a second phase: `approved → syncing → synced`, with the
  same claims, leases, backoff and failure handling. Network errors, timeouts, 5xx, 408, 409
  and 429 are retried; other 4xx are permanent, and the closeout shows the FSM's reason with a
  Retry sync button.
- **A sandbox implementation** (`fsm_sandbox.py`, `truckside fsm-sandbox`) of the contract keeps
  state in memory, requires the token, honours idempotency keys (and rejects a key reused for a
  different request), and is seeded from the same synthetic work orders as the demo. Tests and
  Docker Compose run against it; `GET /work-orders/{id}` shows what was written.

## Consequences

- The idempotency guarantee depends on the FSM supporting keys. For an API that does not, the
  client would need to read before writing (for example, look for an existing follow-up), which
  is slower and racier; that would be a per-vendor adapter concern.
- Steps are not atomic across the FSM: a sync can fail after the note and before completion.
  Retrying converges because earlier steps replay as no-ops.
- The sandbox is not a mock of any real product. It proves the client's behaviour against the
  contract, not compatibility with a specific vendor.
