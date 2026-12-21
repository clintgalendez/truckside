.PHONY: help up automation down reset logs seed test lint check

help:  ## list the targets
	@grep -E "^[a-z-]+:.*## " $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-11s %s\n", $$1, $$2}'

up:  ## build and start the app, worker, FSM sandbox and database (http://localhost:8000)
	docker compose up --build --detach --wait
	@echo "Truckside is running at http://localhost:8000 (office / $${OFFICE_PASSWORD:-local-demo-password})"

automation:  ## also start n8n with the example workflow and send events to it
	AUTOMATION_WEBHOOK_URL=http://n8n:5678/webhook/truckside docker compose --profile automation up --build --detach --wait

down:  ## stop everything, keeping data
	docker compose --profile automation down

reset:  ## stop everything and delete the database, uploads and n8n data
	docker compose --profile automation down --volumes

logs:  ## follow the logs
	docker compose logs --follow

seed:  ## reload the demo data (safe to repeat)
	docker compose run --rm migrate

test:  ## run the test suite against the Compose database
	docker compose up --detach --wait db
	uv run pytest

lint:  ## lint, format check and type check
	uv run ruff check
	uv run ruff format --check
	uv run mypy

check: lint test  ## everything CI runs, except the Docker build
