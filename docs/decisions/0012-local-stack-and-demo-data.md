# 12. Local stack and demo data

- Status: Accepted
- Date: 2026-12-21

## Context

Someone evaluating the project should get from `git clone` to a working office queue with one
command, without an OpenAI key, an FSM account or hand-made data. The same setup should be what
CI checks, so it does not rot.

## Decision

- **Docker Compose** runs PostgreSQL, a one-shot `migrate` service (migrations, then
  `truckside seed`), the web app, the worker and the FSM sandbox. `docker compose up --wait`
  returns once every health check passes. A `Makefile` wraps the common commands.
- **One image** for the web app, worker, migrations and FSM sandbox: a two-stage build with uv
  and the lockfile, no dev dependencies, running as a non-root user, with a health check on
  `/readyz`. Uploads live in a named volume at `/data/media`.
- **Local-only defaults** for every secret in `compose.yaml`, named `local-only-…`, so
  `make up` works with no `.env`. Each can be overridden from the environment or `.env`.
  Published ports bind to `127.0.0.1` only.
- **Seed data** is synthetic: five work orders rescheduled relative to today, and the two sample
  closeouts queued so the worker processes them through the normal pipeline with the demo
  provider. Sample media is copied under random names, as real uploads are. Running the seed
  again updates the work orders and adds nothing else.
- **The test database** lives in the same PostgreSQL container (`truckside_test`, created on
  first start), so `make test` needs no second container.
- **n8n is opt-in** behind the `automation` profile (`make automation`); it is large and most
  evaluations do not need it.
- **CI builds and starts the stack** and waits for the seeded closeouts to reach review.

## Consequences

- The local defaults are not secret. Anyone deploying this must set real values; the names make
  that hard to miss, and `SECURE_COOKIES` defaults to `false` only because the stack serves HTTP.
- The FSM sandbox keeps state in memory, so restarting it forgets earlier syncs. That is
  acceptable for a stand-in and keeps it free of storage.
