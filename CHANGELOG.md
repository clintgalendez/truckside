# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-21

First release.

### Added

- README with screenshots, quick start and trade-offs, and an architecture document covering
  the closeout lifecycle, integrations, data and security.
- Browser tests with Playwright: the capture-to-sync journey, axe-core WCAG 2.2 AA checks on
  every page and state, and keyboard-only sign-in, capture and approval; run in CI with traces.
- One-command local stack: `make up` builds a non-root image and starts PostgreSQL, the app,
  the worker and the FSM sandbox with synthetic demo data (`truckside seed`, safe to repeat);
  `make automation` adds n8n with the example workflow. CI builds and starts the same stack.
- Signed `closeout.synced` events for workflow tools after each sync, with a stable event id,
  and an example n8n workflow that verifies the signature, branches on follow-ups and answers
  only after its action succeeds.
- Sync of approved closeouts to the field service system over REST (note, completion and
  follow-up request) with idempotency keys, retries and a Retry sync action; and
  `truckside fsm-sandbox`, an in-memory implementation of the contract for local runs and tests.
- Office review: sign-in, a queue by status, a closeout page with the voice note, transcript,
  photos and findings beside the editable draft, approval, and retry for failed closeouts.
- `truckside worker`: processes submitted closeouts from a PostgreSQL-backed queue with
  `SKIP LOCKED` claims, renewed leases, exponential backoff and a failed state with the reason.
- Closeout drafting with Structured Outputs (summary, work performed, parts, equipment,
  follow-up) and a deterministic check that flags model or serial numbers with no source in the
  voice note or photos.
- Speech-to-text and photo recognition through the OpenAI API (transcription endpoint and the
  Responses API with Structured Outputs), and a demo provider with synthetic sample media so the
  system runs without an API key.
- Technician capture page: a voice note (recorded in the browser or uploaded) and up to six
  photos per work order, validated by content, with photos normalised and stripped of metadata.
- `POST /webhooks/fsm` receives assigned and updated work orders from the field service system,
  with HMAC signatures, replay protection and out-of-order handling.
- Service foundation: settings from environment variables, JSON logs with a request id, health
  and readiness probes, PostgreSQL with Alembic migrations, and the `truckside` CLI.
- Contribution guide, issue and pull request templates, and architecture decision records.

### Security

- CI actions are pinned to commit SHAs, and checkouts no longer keep the GitHub token.

[Unreleased]: https://github.com/clintgalendez/truckside/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/clintgalendez/truckside/releases/tag/v1.0.0
