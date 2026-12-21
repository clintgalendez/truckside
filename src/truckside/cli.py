"""Command-line entry point: `truckside serve | migrate | seed | worker | fsm-sandbox`."""

import argparse
import sys
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config as AlembicConfig

from truckside import fsm_sandbox, worker
from truckside.config import ConfigError, Settings, load_settings
from truckside.db import make_engine, make_session_factory
from truckside.logs import configure_logging
from truckside.seed import seed


def migrate(settings: Settings) -> None:
    """Apply all database migrations."""
    config = AlembicConfig()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["database_url"] = settings.database_url
    command.upgrade(config, "head")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="truckside")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the web application")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    commands.add_parser("migrate", help="apply database migrations")
    commands.add_parser("seed", help="load synthetic demo data (safe to repeat)")
    commands.add_parser("worker", help="process and sync closeouts in the background")
    sandbox = commands.add_parser("fsm-sandbox", help="run the stand-in field service system")
    sandbox.add_argument("--host", default="127.0.0.1")
    sandbox.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)

    if args.command == "fsm-sandbox":
        # Stands in for another system, so it needs none of Truckside's settings.
        fsm_sandbox.main(args.host, args.port)
        return

    try:
        settings = load_settings()
    except ConfigError as exc:
        sys.exit(str(exc))
    configure_logging(settings)

    match args.command:
        case "serve":
            uvicorn.run(
                "truckside.app:create_app",
                factory=True,
                host=args.host,
                port=args.port,
                log_config=None,
                access_log=False,
                proxy_headers=True,
            )
        case "migrate":
            migrate(settings)
        case "seed":
            engine = make_engine(settings.database_url)
            try:
                with make_session_factory(engine)() as session:
                    seed(session, settings)
            finally:
                engine.dispose()
        case "worker":
            worker.main(settings)
