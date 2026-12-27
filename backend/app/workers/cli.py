import argparse
import json
import signal
from dataclasses import dataclass
from threading import Event
from time import monotonic
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.db.session import (
    build_engine,
    build_session_factory,
)
from app.db.settings import DatabaseSettings
from app.storage.base import DocumentStorage
from app.storage.factory import build_storage
from app.storage.settings import StorageSettings
from app.workers.heartbeat import recover_expired_jobs
from app.workers.ingestion import (
    DEFAULT_WORKER_LEASE_SECONDS,
    run_once,
)


@dataclass(frozen=True, slots=True)
class WorkerOptions:
    once: bool
    workspace_id: UUID | None = None
    poll_seconds: float = 2.0
    lease_seconds: int = DEFAULT_WORKER_LEASE_SECONDS
    recovery_interval: float = 30.0
    recovery_limit: int = 100


def parse_args(
    argv: list[str] | None = None,
) -> WorkerOptions:
    parser = argparse.ArgumentParser(
        description="DocuMind AI background ingestion worker"
    )

    mode = parser.add_mutually_exclusive_group(required=True)

    mode.add_argument(
        "--once",
        action="store_true",
        help="Process at most one available job",
    )

    mode.add_argument(
        "--continuous",
        action="store_true",
        help="Continuously process queued jobs",
    )

    parser.add_argument(
        "--workspace-id",
        type=UUID,
    )

    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=2.0,
    )

    parser.add_argument(
        "--lease-seconds",
        type=int,
        default=DEFAULT_WORKER_LEASE_SECONDS,
    )

    parser.add_argument(
        "--recovery-interval",
        type=float,
        default=30.0,
    )

    parser.add_argument(
        "--recovery-limit",
        type=int,
        default=100,
    )

    args = parser.parse_args(argv)

    if not 0.1 <= args.poll_seconds <= 60:
        parser.error("Poll interval must be between 0.1 and 60 seconds")

    if not 30 <= args.lease_seconds <= 3600:
        parser.error("Lease duration must be between 30 and 3600 seconds")

    if not 1 <= args.recovery_interval <= 600:
        parser.error("Invalid recovery interval")

    if not 1 <= args.recovery_limit <= 100:
        parser.error("Invalid recovery limit")

    return WorkerOptions(
        once=args.once,
        workspace_id=args.workspace_id,
        poll_seconds=args.poll_seconds,
        lease_seconds=args.lease_seconds,
        recovery_interval=args.recovery_interval,
        recovery_limit=args.recovery_limit,
    )


def emit_event(
    event: str,
    **fields: object,
) -> None:
    """Emit structured operational logs, without document text."""

    print(
        json.dumps(
            {"event": event, **fields},
            sort_keys=True,
        ),
        flush=True,
    )


def run_loop(
    session_factory: sessionmaker[Session],
    storage: DocumentStorage,
    options: WorkerOptions,
    stop: Event,
) -> int:
    """Run worker iterations until shutdown is requested."""

    next_recovery = 0.0

    while not stop.is_set():
        try:
            now = monotonic()

            if now >= next_recovery:
                recovered = recover_expired_jobs(
                    session_factory,
                    workspace_id=options.workspace_id,
                    limit=options.recovery_limit,
                )

                next_recovery = monotonic() + options.recovery_interval

                if recovered:
                    emit_event(
                        "expired_jobs_recovered",
                        count=recovered,
                    )

            if stop.is_set():
                break

            result = run_once(
                session_factory,
                storage,
                workspace_id=options.workspace_id,
                lease_seconds=options.lease_seconds,
                max_size_bytes=storage.max_size_bytes,
            )

            if result.status != "idle" or options.once:
                emit_event(
                    "ingestion_job_result",
                    status=result.status,
                    job_id=(str(result.job_id) if result.job_id else None),
                    document_id=(
                        str(result.document_id) if result.document_id else None
                    ),
                    error_code=result.error_code,
                )

        except Exception as error:
            emit_event(
                "worker_iteration_error",
                error_type=type(error).__name__,
            )

            if options.once:
                return 1

            stop.wait(max(options.poll_seconds, 5.0))

            continue

        if options.once:
            return 0 if result.status in ("idle", "succeeded") else 1

        if result.status == "idle":
            stop.wait(options.poll_seconds)

    return 0


def main(
    argv: list[str] | None = None,
) -> int:
    options = parse_args(argv)

    stop = Event()
    engine = None
    previous_handlers = {}

    def request_shutdown(signum, frame):
        stop.set()

    try:
        for signum in (
            signal.SIGINT,
            signal.SIGTERM,
        ):
            previous_handlers[signum] = signal.signal(
                signum,
                request_shutdown,
            )

        engine = build_engine(DatabaseSettings())

        session_factory = build_session_factory(engine)

        storage = build_storage(StorageSettings())

        emit_event(
            "worker_started",
            mode=("once" if options.once else "continuous"),
            lease_seconds=options.lease_seconds,
            poll_seconds=options.poll_seconds,
        )

        return run_loop(
            session_factory,
            storage,
            options,
            stop,
        )

    except Exception as error:
        emit_event(
            "worker_fatal_error",
            error_type=type(error).__name__,
        )

        return 1

    finally:
        if engine is not None:
            engine.dispose()

        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)

        emit_event("worker_stopped")


if __name__ == "__main__":
    raise SystemExit(main())
