# 4. Signed webhooks and out-of-order delivery

- Status: Accepted
- Date: 2026-12-21

## Context

The field service management (FSM) system tells Truckside about assigned and updated work orders
by POSTing to a public URL. Anyone can reach that URL, so the service must know a request really
came from the FSM. Webhook senders also retry on timeouts and deliver events concurrently, so the
same event can arrive twice and an older update can arrive after a newer one.

## Decision

- **Authenticity**: the sender signs `"<unix timestamp>.<raw body>"` with HMAC-SHA256 and a shared
  secret, sent as `FSM-Signature: t=<timestamp>,v1=<hex digest>`. The receiver recomputes it over
  the exact bytes received, compares in constant time, and rejects timestamps more than five
  minutes from its clock (replay protection). Several `v1` values are accepted so the sender can
  sign with an old and a new secret while rotating. The same scheme signs Truckside's own outbound
  webhooks, so one module (`signatures.py`) and one set of tests covers both directions.
- **Validation after authentication**: the body is parsed only after the signature passes, with
  strict Pydantic models that ignore unknown fields (the FSM can add fields without breaking us)
  and reject missing time zones, unknown statuses and unsafe ids. Validation errors are returned
  without echoing the input. Bodies over 1 MiB are refused before parsing.
- **Idempotency and ordering**: work orders are upserted by the FSM's id with a single
  `INSERT … ON CONFLICT DO UPDATE … WHERE stored.fsm_updated_at < incoming.fsm_updated_at`.
  Replays and stale events become no-ops without a separate table of processed event ids.
- **Unknown event types** get `202 Accepted` and are ignored, so the sender stops retrying them.

## Consequences

- No event-id store to grow and prune; correctness relies on the FSM's `updated_at` being
  monotonic per work order, which is the usual contract for "last modified" fields.
- Two events with the same `updated_at` but different content would keep the first. That would be
  a sender bug; the log line records `applied=false` so it can be spotted.
- Clock skew of more than five minutes between the FSM and Truckside would reject every webhook;
  servers are expected to run NTP.
