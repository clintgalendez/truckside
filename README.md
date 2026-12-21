# Truckside

Turn a field technician's voice note and job-site photos into a reviewed job closeout, then sync
it to the field service management (FSM) system and let workflow tools react to it.

[![CI](https://github.com/clintgalendez/truckside/actions/workflows/ci.yml/badge.svg)](https://github.com/clintgalendez/truckside/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

## The problem

At the end of a job, a plumber, electrician or HVAC technician has to write up what they found,
what they did, the parts they used, the equipment's model and serial number, and whether the
customer needs follow-up work. They do it on a phone, in a van, between jobs, so closeout notes
arrive late, thin or not at all. Office staff then re-type them into the FSM system, and model
and serial numbers, which drive warranty claims and equipment history, get mistyped along the
way.

Truckside lets the technician **talk for thirty seconds and snap the nameplate**. Speech-to-text
and image recognition turn that into a structured draft. The office **checks the draft against
the evidence** (Truckside flags any model or serial number that appears in neither the voice note
nor the photos), corrects it, and approves it. The approved closeout is written to the FSM over
REST, and a signed webhook lets n8n, Make or Zapier take it from there.

## Screenshots

| Technician, on a phone | Office review: evidence beside the editable draft |
| --- | --- |
| ![Capture page on a phone: job details, voice note recorder and photo upload](docs/images/capture-phone.png) | ![Review page: voice note, transcript, nameplate photo with recognised make, model and serial, and the draft with an automatic check warning that the drafted serial W23-118824 does not match the photo's W23-118842](docs/images/office-review.png) |

The review page above shows the demo data doing its job: the drafted serial number has two digits
transposed (W23-118824), and the automatic check points at the nameplate photo, which reads
W23-118842.

![Office queue with closeouts grouped by status](docs/images/office-queue.png)

## How it works

```mermaid
flowchart LR
  FSM[(FSM system)] -- "signed webhook:<br/>work order assigned/updated" --> APP
  TECH([Technician's phone]) -- "capture link:<br/>voice note + photos" --> APP
  subgraph Truckside
    APP[Web app<br/>FastAPI + Jinja] <--> DB[(PostgreSQL<br/>data + work queue)]
    WORKER[Worker] <--> DB
  end
  WORKER -- "speech-to-text, photo findings,<br/>structured draft" --> AI[OpenAI<br/>or offline demo provider]
  OFFICE([Office staff]) -- "review, edit, approve" --> APP
  WORKER -- "REST + Idempotency-Key:<br/>note, completion, follow-up" --> FSM
  WORKER -- "signed closeout.synced" --> N8N[n8n / Make / Zapier]
```

1. The FSM sends **signed webhooks** when work orders are assigned or changed. Truckside verifies
   the HMAC signature and timestamp and ignores out-of-order deliveries.
2. Each work order gets an **unguessable capture link**. The technician opens it on a phone,
   records a voice note in the browser (or attaches a recording) and adds up to six photos.
   Uploads are size-limited, type-checked by content, and photos are re-encoded without metadata.
3. A **worker** claims the closeout from a PostgreSQL queue (`FOR UPDATE SKIP LOCKED`, leases,
   retries with backoff). It transcribes the voice note, extracts make, model and serial from
   each photo, drafts the closeout with Structured Outputs, and **checks the draft against the
   evidence**.
4. The **office** sees the evidence beside the editable draft, with every automatic check and AI
   note listed, and approves it.
5. The worker **syncs** the approved closeout to the FSM's REST API with idempotency keys, then
   sends a signed **`closeout.synced`** event. Failures retry; rejections show the reason and a
   Retry button.

More detail, including the closeout lifecycle, is in [docs/architecture.md](docs/architecture.md).
Every significant choice has a decision record in [docs/decisions/](docs/decisions/README.md).

## Tech stack

| Area | Choice |
| --- | --- |
| Language | Python 3.15, strict typing (mypy `--strict`), Ruff for lint and format |
| Web | FastAPI, Jinja templates, plain CSS and a little progressive-enhancement JavaScript |
| Data | PostgreSQL 18, SQLAlchemy 2, Alembic migrations, psycopg 3 |
| AI | OpenAI Python SDK: `gpt-transcribe` for speech, Responses API with image input and Structured Outputs for photos and drafts; an offline demo provider for everything else |
| Integrations | REST client with idempotency keys (httpx2), HMAC-signed webhooks in and out, an n8n workflow |
| Ops | uv with a lockfile, Docker (non-root image), Docker Compose, Makefile, structlog JSON logs, health and readiness checks, Dependabot |
| Tests | pytest against real PostgreSQL, Playwright, axe-core, GitHub Actions |

## Quick start

You need Docker (with Compose) and `make`. No API keys or accounts.

```sh
git clone https://github.com/clintgalendez/truckside.git
cd truckside
make up
```

`make up` builds the image and starts PostgreSQL, the web app, the worker and a stand-in FSM,
then loads synthetic demo data: five work orders and two closeouts that the worker processes with
the offline demo provider. When it returns:

- Open <http://localhost:8000> and sign in as `office` / `local-demo-password`.
- **Closeouts** shows the two demo closeouts. The worker picks them up as soon as it starts, so
  they reach **Needs review** within a few seconds; if they are still under **Processing**,
  refresh. Approve one, then open it again to see it synced to the FSM (the worker polls every
  two seconds). The stand-in FSM's record is at
  `curl -H "Authorization: Bearer local-only-fsm-api-token" localhost:8090/work-orders/WO-20417`.
- **Work orders** lists the capture links. Open one on your phone or in a narrow window to send a
  closeout as a technician. In demo mode, the bundled sample files in
  `src/truckside/demo/media/` get scripted results; any other file is accepted and labelled
  "not analysed".

Other commands: `make automation` (adds n8n at <http://localhost:5678> with the example workflow
receiving events), `make logs`, `make down`, `make reset` (deletes all data), `make help`.

All secrets in `compose.yaml` are local-only defaults so this works out of the box. Override them
in the environment or a `.env` file before running it anywhere else.

### With OpenAI

Put these in `.env` (or your shell) and run `make up` again:

```sh
AI_PROVIDER=openai
OPENAI_API_KEY=sk-...
```

Model names, the timeout and every other setting are listed in [.env.example](.env.example).

## Tests

```sh
make test                           # unit and integration tests (needs uv and the Compose database)
make lint                           # Ruff, format check, mypy --strict

uv run playwright install chromium  # once
uv run pytest -m e2e                # browser tests
```

- **Unit and integration tests** run against a real PostgreSQL database: webhook signatures and
  ordering, upload validation, the capture and office pages, the OpenAI provider (the real SDK
  against a mocked HTTP transport), the evidence check, queue concurrency, leases and retries,
  FSM sync and idempotency, and outbound events.
- **Browser tests** (Playwright, Chromium) start the app, worker and FSM stand-in and walk the
  whole journey from capture to sync, run **axe-core** (WCAG 2.2 A and AA rules) on every page and
  state, and do sign-in, capture and approval **with the keyboard only**.
- **CI** runs lint, types, the build, both test suites, and starts the Docker Compose stack to
  check that the demo data reaches review. Failed browser runs upload Playwright traces.

See [CONTRIBUTING.md](CONTRIBUTING.md) for running the app outside Docker.

## Project structure

```text
src/truckside/
  app.py, cli.py, config.py   app factory, `truckside` command, validated settings
  work_orders.py              inbound FSM webhook
  capture.py, uploads.py      technician capture page and upload checks
  ai.py, drafting.py          AI provider interface, OpenAI provider, evidence check
  worker.py                   PostgreSQL work queue: processing and sync
  auth.py, office.py, review.py   office sign-in, queue, review and approval
  fsm.py, fsm_sandbox.py      FSM REST client and its stand-in
  automation.py, outbound.py  signed outbound events, shared HTTP error handling
  signatures.py               HMAC webhook signatures (both directions)
  models.py, db.py, migrations/   schema and migrations
  seed.py, demo/              synthetic demo data, sample media, demo provider
  templates/, static/         HTML, CSS, JavaScript
tests/                        unit and integration tests; e2e/ for browser tests
integrations/n8n/             example n8n workflow for closeout.synced
docs/                         architecture, decision records, screenshots
scripts/make_sample_media.py  regenerates the synthetic voice notes and photos
compose.yaml, Dockerfile, Makefile
```

## Skills demonstrated

| Skill | Where |
| --- | --- |
| Speech-to-text | `OpenAIProvider.transcribe` in [`ai.py`](src/truckside/ai.py): job-aware prompt, error classification; browser recording in [`capture.js`](src/truckside/static/capture.js) (#6, #5) |
| Image recognition | `analyse_photo` in [`ai.py`](src/truckside/ai.py): image input with a strict schema for make, model, serial and legibility (#6) |
| LLM output you can trust | Structured Outputs drafts and a deterministic [evidence check](src/truckside/drafting.py) that flags numbers the evidence does not support; [ADR 7](docs/decisions/0007-check-drafts-against-evidence.md) (#7) |
| Custom business app | Mobile [capture page](src/truckside/capture.py) and [office review](src/truckside/office.py) with validated edits ([`review.py`](src/truckside/review.py)) (#5, #9) |
| REST API integration | [`fsm.py`](src/truckside/fsm.py) with idempotency keys and retry classification; a [stand-in FSM](src/truckside/fsm_sandbox.py) implementing the contract (#10) |
| Webhooks | Signed, replay-protected [inbound](src/truckside/work_orders.py) and [outbound](src/truckside/automation.py) webhooks sharing [`signatures.py`](src/truckside/signatures.py) (#4, #11) |
| Workflow automation | [n8n workflow](integrations/n8n/) that verifies signatures, branches, and acknowledges only after its action succeeds so failures are retried; tested against a real n8n (#11) |
| PostgreSQL | [Schema and migrations](src/truckside/migrations/versions/), upserts that ignore stale events, a [work queue](src/truckside/worker.py) with `SKIP LOCKED`, leases and guarded writes (#3, #4, #8) |
| Reliability | Retries with backoff, lease renewal, permanent vs transient errors, at-least-once events with stable ids (#8, #10, #11) |
| Security | HMAC signatures, unguessable capture links, upload checks, session auth with an origin check, security headers, non-root container, pinned CI actions (#4, #5, #9, #12) |
| Accessibility | Labelled forms, error summaries that take focus, skip link, keyboard-only and axe-core tests in [`tests/e2e/`](tests/e2e/) (#13) |
| Testing | 200+ tests against real PostgreSQL, the OpenAI SDK against a mocked transport, browser journeys in CI (all issues, #13) |
| Delivery | One-command [Compose stack](compose.yaml), [CI](.github/workflows/ci.yml), Dependabot, Conventional Commits, [decision records](docs/decisions/README.md) (#2, #12) |

Numbers in brackets are the [issues](https://github.com/clintgalendez/truckside/issues?q=is%3Aissue);
each links to the pull request that closed it.

## Trade-offs

- **Demo provider by default.** Anyone can run the whole system with no key or cost, and the tests
  are deterministic. The OpenAI provider is tested against the real SDK with a mocked HTTP
  transport, **not against the live API**: this repository has never made a paid call. Expect to
  tune prompts on real recordings.
- **PostgreSQL as the queue** instead of Redis or a broker: one less service, and the job state
  lives with the data it describes. It suits this volume (closeouts per day, not per second).
- **A generic FSM contract** rather than one vendor's API. The client is one small class; mapping
  to a real product's API is a per-vendor adapter.
- **Server-rendered pages** instead of a SPA: fast on poor mobile connections, accessible by
  default, and less code. The cost is full page loads in the office.
- **One shared office account.** Fine for a small office, but `approved_by` cannot tell people
  apart. See [ADR 9](docs/decisions/0009-office-sign-in-and-session.md).
- **Uploads on a local volume.** Simple, but a multi-server deployment needs object storage.

## Next steps

- Per-person office accounts or SSO, and sign-in rate limiting.
- Offline capture for poor signal: a service worker that queues the upload and sends it later.
- Media in object storage, with a retention policy for voice notes and photos.
- An evaluation set of real (consented, anonymised) closeouts to measure transcription and
  extraction accuracy before changing models or prompts.
- An adapter for a specific FSM product, and a delivery log for outbound events.

## License

[MIT](LICENSE)
