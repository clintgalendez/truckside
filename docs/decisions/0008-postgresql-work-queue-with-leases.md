# 8. PostgreSQL work queue with leases

- Status: Accepted
- Date: 2026-12-21

## Context

Processing a closeout makes up to eight AI calls and takes from seconds to minutes; syncing it
calls the field service system. Both fail transiently, must survive restarts, and must never run
twice at once for the same closeout. The project already depends on PostgreSQL.

## Decision

Use the `closeouts` table itself as the queue instead of adding a broker (Redis, RabbitMQ, SQS).

- **Claim** with one statement: `UPDATE … WHERE id = (SELECT id … WHERE due ORDER BY
  next_attempt_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING …`. Concurrent workers skip rows
  another transaction has locked, so they never take the same closeout. The claim is committed
  before any slow work, so no transaction stays open during AI calls.
- **Lease and token**: a claim sets `lease_expires_at` to 15 minutes from now and a random
  `claim_token`. A closeout whose lease expired (worker killed mid-run) is claimable again.
- **Guarded writes**: results and failures are written with `WHERE claim_token = :mine AND
  status = 'processing'`. A worker that lost its lease finds zero rows and discards its results.
- **Retries**: transient AI errors and unexpected exceptions put the closeout back in the queue
  with exponential backoff (30 s doubling to a one-hour cap); after five attempts, or on a
  permanent error, it becomes `failed` with the reason in `last_error`, visible to the office,
  who can retry it.
- **Time** comes from the database clock in every comparison, so worker clocks do not matter.
  The claim uses `statement_timestamp()`, not `now()`: `now()` is fixed when the caller's
  transaction began and would hide closeouts that became due since (found by a test whose
  session had an older transaction open).
- The worker polls every two seconds when idle, finishes the current closeout on SIGTERM, and
  waits out database connection errors instead of exiting.

## Consequences

- No extra infrastructure, and queue state is transactional with the data it describes: the
  office can see and act on it with ordinary queries.
- Polling adds up to two seconds of latency and a cheap indexed query per worker every two
  seconds. `LISTEN/NOTIFY` could remove that if it ever matters.
- At-least-once semantics: if a worker finishes the AI calls but dies before writing, the next
  worker repeats them. That costs money, not correctness, because results are only written once.
- The worker renews its lease before each AI call, so a long closeout (six photos, slow
  responses) stays with one worker. Each call is bounded by the client timeout and retries, well
  under 15 minutes. If a renewal finds the claim gone, the worker stops before making more paid
  calls. A crashed worker's closeout still becomes claimable within one lease.
