# 11. Outbound events for workflow tools

- Status: Accepted
- Date: 2026-12-21

## Context

Companies that run field service often automate around their main systems with n8n, Make or
Zapier: tell the customer the job is done, open a follow-up in the CRM, post to a team channel.
They should not have to poll Truckside to do that, and they should be able to trust that a
request claiming to come from Truckside did.

## Decision

- **One event, `closeout.synced`**, sent after the FSM write succeeds, to
  `AUTOMATION_WEBHOOK_URL` if set. It carries the work order, customer, technician, who
  approved it and the approved closeout. Sending only after the sync means automations never act
  on something the system of record does not have yet.
- **Signed** with the same timestamped HMAC scheme as inbound webhooks (ADR 4), in a
  `Truckside-Signature` header with its own secret (`AUTOMATION_WEBHOOK_SECRET`).
- **At least once, with a stable id**: the event is part of the sync job. If the receiver is down
  or returns 5xx, 408, 409 or 429, the whole sync retries with backoff; the FSM writes replay as
  no-ops (ADR 10) and the event is re-sent with the same `id` (`evt_closeout_<id>_synced`), built
  from stored data only, so the body is identical. Receivers make their actions idempotent on
  `id`. Other 4xx responses
  fail the closeout with a readable reason and a Retry sync button.
- **Errors and logs name the hook, not the URL**, because n8n, Make and Zapier URLs often work
  as secrets.
- **An n8n workflow** in `integrations/n8n/` shows the receiving side: verify the signature over
  the raw body, branch on whether a follow-up is needed, and answer 200 only after the action
  succeeds, so a failure downstream becomes a 500 that Truckside retries. The action gets the
  event `id` as its idempotency key. It does not use n8n's Remove Duplicates node: tested against
  n8n 3.6.8, that node records an id even when a later node fails, which turns a retry into a
  silent loss.

## Consequences

- No outbox table: an event cannot be "lost" between the FSM write and the send, because the
  closeout stays in `syncing`/`approved` until both succeed. The cost is that a broken receiver
  holds the closeout out of `synced`; that is visible in the office and fixable with Retry sync.
- A single URL. Several subscribers, per-event subscriptions or replaying history would need
  a subscriptions table and a delivery log; a workflow tool can fan out from one hook instead.
- The n8n example reads the secret with `$env`, which needs `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`
  and `NODE_FUNCTION_ALLOW_BUILTIN=crypto`. That is fine for a single-tenant instance; a shared
  n8n instance should keep env access blocked and store the secret another way.
