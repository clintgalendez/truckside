# Contributing

Thanks for helping. This guide covers how changes are made, from issue to merge.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Docker. uv installs the right Python version.

```sh
uv sync                  # create .venv with the app and dev tools
make up                  # the full stack in Docker, with demo data: http://localhost:8000
```

`make up` also starts PostgreSQL on `localhost:5433` with a separate `truckside_test` database,
which is where the tests run by default. Set `TEST_DATABASE_URL` to use another one. The tests
drop and recreate its `public` schema, so never point it at data you want to keep.

To run the app from your checkout instead of the container, copy `.env.example` to `.env`, then
`uv run truckside migrate && uv run truckside seed`, and start `uv run truckside serve`,
`uv run truckside worker` and `uv run truckside fsm-sandbox` (with `FSM_API_TOKEN` set) in
separate terminals.

## Checks

Run these before pushing; CI runs the same ones on every pull request.

```sh
make check               # all of the below

uv run ruff check        # lint
uv run ruff format       # format
uv run mypy              # strict type checks
uv run pytest            # unit and integration tests

# Browser tests: Playwright journeys, axe-core checks on every page, keyboard-only use
uv run playwright install chromium   # once
uv run pytest -m e2e                 # add --headed to watch, --tracing on to record
```

CI runs the browser tests in Chromium and uploads Playwright traces when they fail (open one
with `uv run playwright show-trace <file>`). It also builds the Docker image and checks that the Compose stack starts and processes the demo
data (the `docker` job).

## Workflow

1. **Start from an issue.** Each unit of work has an issue with context, scope and acceptance
   criteria. Open one with the feature or bug template if none exists.
2. **Branch from `main`** using `<type>/<issue>-<short-description>`, for example
   `feat/5-capture-page` or `fix/21-photo-rotation`.
3. **Commit in small steps** using [Conventional Commits](https://www.conventionalcommits.org/):
   `feat(capture): validate audio by content`, `fix(worker): …`, `docs: …`, `test: …`,
   `ci: …`, `build: …`, `chore: …`.
4. **Open a pull request** with the template: what changed, why, how it was tested, and
   `Closes #N`. Keep it focused on one issue.
5. **Merge when CI is green.** `main` is protected: changes land only through pull requests with
   passing checks, and they are squash-merged so each issue becomes one commit on `main`.

## Standards

- Tests come with the change. Prefer tests that would catch a real regression over tests that
  only raise coverage.
- Validate input at trust boundaries (webhooks, uploads, forms, AI output) and handle errors
  explicitly. Log with structlog key-value pairs, never with personal data or secrets.
- Record significant or non-obvious decisions as an ADR in `docs/decisions/` (see ADR 1).
- Update `CHANGELOG.md` under `Unreleased` for user-visible changes.
- Never commit secrets, tokens or real personal data. All sample data must be synthetic.
