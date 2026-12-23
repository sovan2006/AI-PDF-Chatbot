import argparse
import json
import sys
from dataclasses import asdict
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.services.ingestion_backfill import backfill_jobs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Backfill missing DocuMind ingestion jobs."
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create jobs instead of performing a dry-run.",
    )

    parser.add_argument(
        "--confirm-offline",
        action="store_true",
        help="Confirm all API and worker processes are stopped.",
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=100,
    )

    scope = parser.add_mutually_exclusive_group()

    scope.add_argument(
        "--workspace-id",
        type=UUID,
    )

    scope.add_argument(
        "--all-workspaces",
        action="store_true",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not 1 <= args.limit <= 500:
        parser.error("--limit must be between 1 and 500.")

    if args.apply and not args.confirm_offline:
        parser.error("--apply requires --confirm-offline.")

    if args.apply and not (args.workspace_id or args.all_workspaces):
        parser.error("--apply requires --workspace-id or --all-workspaces.")

    engine = None

    try:
        settings = Settings()

        if settings.environment not in {
            "development",
            "testing",
        }:
            print(
                "Backfill disabled in this environment.",
                file=sys.stderr,
            )
            return 1

        database_settings = DatabaseSettings()

        url = make_url(database_settings.database_url.get_secret_value())

        if (
            url.host not in {"localhost", "127.0.0.1"}
            or url.database != "documind"
            or url.username != "documind_app"
        ):
            print(
                "Backfill requires the local DocuMind database.",
                file=sys.stderr,
            )
            return 1

        engine = build_engine(database_settings)

        factory = build_session_factory(engine)

        with factory.begin() as session:
            session.execute(text("SET LOCAL statement_timeout = '30s'"))

            if not args.apply:
                session.execute(text("SET TRANSACTION READ ONLY"))

            result = backfill_jobs(
                session,
                workspace_id=args.workspace_id,
                apply=args.apply,
                limit=args.limit,
            )

        print(
            json.dumps(
                {
                    "mode": "apply" if args.apply else "dry-run",
                    **asdict(result),
                },
                sort_keys=True,
            )
        )

        return 0

    except Exception as exc:
        print(
            f"Backfill failed: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1

    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
