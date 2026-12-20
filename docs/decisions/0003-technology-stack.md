# 3. Technology stack

- Status: Accepted
- Date: 2026-12-20

## Context

The work is AI integration, HTTP integrations and a few business screens. It needs mature
libraries for OpenAI, HTTP, PostgreSQL and image handling, strict static checks, and a stack a
small team can run cheaply. Low-code platforms (Bubble, FlutterFlow) and workflow tools (n8n,
Make, Zapier) are fast for prototypes, but their logic is hard to review, test and version in a
repository, which is what this project needs to show.

## Decision

| Concern | Choice | Why |
| --- | --- | --- |
| Language | Python 3.15, mypy strict | The reference language for the OpenAI SDK and most AI tooling; strict typing catches integration mistakes early |
| Packaging | uv with a committed `uv.lock` | Fast, reproducible installs from one lockfile |
| Web | FastAPI with Jinja2 templates | Typed request handling and validation; server-rendered pages need no build step |
| Validation | Pydantic 2, pydantic-settings | One model library for config, webhooks, forms and AI Structured Outputs |
| Database | PostgreSQL 18, SQLAlchemy 2, Alembic | Transactions and `SKIP LOCKED` for the work queue; versioned migrations |
| AI | OpenAI Python SDK: transcription endpoint and the Responses API | Speech-to-text, image input and Structured Outputs from one vendor |
| HTTP client | httpx2 | The FSM client and the OpenAI SDK share it, so `httpx2.MockTransport` mocks both in tests (amended by ADR 6: originally httpx and respx) |
| Images | Pillow | Verifies uploads are real images and downscales them before upload |
| Logging | structlog, JSON lines | Structured logs that a log platform can query |
| Quality | Ruff (lint and format), mypy, pytest, Playwright | One fast linter and formatter, strict types, real-browser tests |
| Workflow tool | n8n (example workflow) | Self-hostable for free, so the example runs locally without an account |

Versions are the current stable releases at the time of writing, pinned through `uv.lock` and kept
current by Dependabot.

## Consequences

- One language end to end; the UI is server-rendered with a little progressive-enhancement
  JavaScript, so there is no front-end build. That rules out a static GitHub Pages demo; the README
  uses screenshots instead and Docker Compose gives a one-command local demo.
- Workflow tools consume Truckside's webhooks rather than hosting its core logic, so the logic is
  covered by tests in this repository.
- Synchronous SQLAlchemy and request handlers keep the code simple. Slow work (AI calls, FSM sync)
  runs in the worker, so request threads never wait on a model.
