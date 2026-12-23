import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.services.chunk_backfill import (
    DEFAULT_BATCH_LIMIT,
    MAX_BATCH_LIMIT,
    backfill_chunks,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill missing chunks for successfully ingested DocuMind documents."
        ),
    )

    scope = parser.add_mutually_exclusive_group(required=True)

    scope.add_argument(
        "--workspace-id",
        type=UUID,
        help="Restrict backfill to one workspace.",
    )

    scope.add_argument(
        "--all-workspaces",
        action="store_true",
        help="Explicitly include all workspaces.",
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_BATCH_LIMIT,
        help="Maximum documents to inspect in one batch.",
    )

    parser.add_argument(
        "--after-document-id",
        type=UUID,
        help="Continue after a previous document UUID.",
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write chunks. Default behavior is dry-run.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    options = parser.parse_args(argv)

    if not 1 <= options.limit <= MAX_BATCH_LIMIT:
        parser.error(f"--limit must be between 1 and {MAX_BATCH_LIMIT}")

    engine = None

    try:
        engine = build_engine(DatabaseSettings())
        factory = build_session_factory(engine)

        with factory.begin() as session:
            result = backfill_chunks(
                session,
                workspace_id=options.workspace_id,
                limit=options.limit,
                after_document_id=options.after_document_id,
                dry_run=not options.apply,
            )

    except (SQLAlchemyError, ValueError):
        print(
            "Chunk backfill failed. Transaction not completed.",
            file=sys.stderr,
        )

        return 1

    finally:
        if engine is not None:
            engine.dispose()

    print(
        json.dumps(
            {
                "mode": ("apply" if options.apply else "dry_run"),
                **asdict(result),
            },
            default=str,
            indent=2,
            sort_keys=True,
        )
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
