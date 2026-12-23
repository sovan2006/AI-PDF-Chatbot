import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from uuid import UUID

from app.core.config import Settings
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.services.reconciliation import reconcile_documents
from app.storage.factory import build_storage
from app.storage.settings import StorageSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DocuMind AI document recovery maintenance."
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply repairs instead of performing a dry-run.",
    )

    parser.add_argument(
        "--confirm-offline",
        action="store_true",
        help="Confirm that all API and ingestion processes are stopped.",
    )

    parser.add_argument(
        "--min-age-minutes",
        type=int,
        default=60,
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

    if args.apply and not args.confirm_offline:
        parser.error("--apply requires --confirm-offline")

    if args.apply and not (args.workspace_id or args.all_workspaces):
        parser.error("--apply requires --workspace-id or --all-workspaces")

    if not 1 <= args.min_age_minutes <= 10080:
        parser.error("Minimum age must be between 1 and 10080 minutes.")

    if not 1 <= args.limit <= 500:
        parser.error("Limit must be between 1 and 500.")

    engine = None

    try:
        settings = Settings()
        storage_settings = StorageSettings()

        if settings.environment not in {"development", "testing"}:
            print(
                "Reconciliation is disabled in this environment.",
                file=sys.stderr,
            )
            return 1

        if args.apply and storage_settings.storage_backend != "local":
            print(
                "Apply mode currently supports local storage only.",
                file=sys.stderr,
            )
            return 1

        engine = build_engine(DatabaseSettings())
        factory = build_session_factory(engine)

        storage = build_storage(storage_settings) if args.apply else None

        results = reconcile_documents(
            factory,
            storage,
            apply=args.apply,
            older_than_minutes=args.min_age_minutes,
            limit=args.limit,
            workspace_id=args.workspace_id,
            max_size_bytes=storage_settings.storage_max_bytes,
        )

        for item in results:
            print(json.dumps(asdict(item), default=str))

        summary = Counter(item.action for item in results)

        print(
            json.dumps(
                {
                    "mode": "apply" if args.apply else "dry-run",
                    "total": len(results),
                    "results": dict(summary),
                },
                sort_keys=True,
            )
        )

        if any(item.action in {"deferred", "changed"} for item in results):
            return 1

        return 0

    except Exception as exc:
        print(
            f"Maintenance failed: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1

    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
