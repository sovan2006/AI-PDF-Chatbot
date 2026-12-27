"""Run the persistent embedding worker as a standalone service."""

import argparse
import json
import signal
import sys
import time
from collections.abc import Callable
from uuid import UUID

from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.services.embedding_scheduler import enqueue_next_missing_job
from app.services.embedding_worker import register_profile, run_one


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DocuMind AI embedding worker")

    scope = parser.add_mutually_exclusive_group(required=True)

    scope.add_argument(
        "--workspace-id",
        type=UUID,
        help="Process only the specified workspace.",
    )

    scope.add_argument(
        "--all-workspaces",
        action="store_true",
        help="Explicitly process all workspaces.",
    )

    parser.add_argument(
        "--watch",
        action="store_true",
        help="Continuously process jobs until interrupted.",
    )

    parser.add_argument(
        "--existing-jobs-only",
        action="store_true",
        help="Process existing jobs without scheduling missing jobs.",
    )

    parser.add_argument(
        "--lease-seconds",
        type=int,
        default=120,
    )

    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=2.0,
    )

    parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
    )

    return parser


def main(
    argv: list[str] | None = None,
    *,
    stop_requested: Callable[[], bool] | None = None,
    wait_for_poll: Callable[[float], None] | None = None,
) -> int:
    def should_stop() -> bool:
        return stop_requested is not None and stop_requested()

    parser = build_parser()
    args = parser.parse_args(argv)

    if not 1 <= args.lease_seconds <= 3600:
        parser.error("Lease duration must be between 1 and 3600 seconds.")

    if not 0.2 <= args.poll_seconds <= 60:
        parser.error("Poll interval must be between 0.2 and 60 seconds.")

    if not 1 <= args.max_attempts <= 10:
        parser.error("Maximum attempts must be between 1 and 10.")

    database_engine = None
    stage = "settings"

    try:
        settings = EmbeddingSettings()

        if not settings.enabled:
            print(
                "Embedding worker is disabled.",
                file=sys.stderr,
            )
            return 1

        stage = "model_initialization"
        embedding_engine = load_embedding_engine(settings)

        stage = "database_initialization"
        database_engine = build_engine(DatabaseSettings())
        factory = build_session_factory(database_engine)

        stage = "profile_registration"

        with factory.begin() as session:
            register_profile(
                session,
                embedding_engine.profile,
            )

        while not should_stop():
            scheduled_job = None

            if not args.existing_jobs_only:
                stage = "scheduling"

                with factory.begin() as session:
                    scheduled_job = enqueue_next_missing_job(
                        session,
                        embedding_engine.profile.profile_id,
                        workspace_id=args.workspace_id,
                        max_attempts=args.max_attempts,
                    )

            if should_stop():
                break

            stage = "worker_execution"

            result = run_one(
                factory,
                embedding_engine,
                workspace_id=args.workspace_id,
                lease_seconds=args.lease_seconds,
            )

            print(
                json.dumps(
                    {
                        "status": result.status,
                        "scheduled": scheduled_job is not None,
                        "recovered": result.recovered_job_id is not None,
                        "segment_count": result.segment_count,
                        "error_code": result.error_code,
                    }
                ),
                flush=True,
            )

            if should_stop():
                break

            if not args.watch:
                return 1 if result.status in ("failed", "lease_lost") else 0

            if result.status == "idle":
                if wait_for_poll is None:
                    time.sleep(args.poll_seconds)
                else:
                    wait_for_poll(args.poll_seconds)

        print("Embedding worker stopped.", flush=True)
        return 0

    except KeyboardInterrupt:
        print("Embedding worker stopped.", flush=True)
        return 0

    except Exception as exc:
        print(
            f"Embedding worker failed during {stage}: {type(exc).__name__}.",
            file=sys.stderr,
        )
        return 1

    finally:
        if database_engine is not None:
            database_engine.dispose()


def run_cli(argv: list[str] | None = None) -> int:
    """Install cooperative shutdown handlers for the worker process."""

    stopping = False

    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True

    def is_stopping() -> bool:
        return stopping

    def interruptible_wait(seconds: float) -> None:
        deadline = time.monotonic() + seconds

        while not stopping:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                return

            time.sleep(min(remaining, 0.2))

    previous_handlers = {}

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(
                signum,
                request_stop,
            )

        return main(
            argv,
            stop_requested=is_stopping,
            wait_for_poll=interruptible_wait,
        )
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(run_cli())
