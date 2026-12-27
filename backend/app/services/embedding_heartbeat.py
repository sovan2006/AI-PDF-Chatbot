"""Maintain an embedding job lease during long-running inference."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event, Thread

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.services.embedding_queue import (
    EmbeddingJobClaim,
    renew_lease,
)


@contextmanager
def keep_lease_alive(
    factory: sessionmaker[Session],
    claim: EmbeddingJobClaim,
    *,
    lease_seconds: int,
) -> Iterator[Event]:
    """Renew a claimed job using independent database transactions.

    The yielded event is set if ownership cannot be maintained.
    """

    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
        raise ValueError("Invalid lease duration.")

    stop = Event()
    lost = Event()

    interval = min(lease_seconds / 3, 30.0)

    def heartbeat() -> None:
        while not stop.wait(interval):
            try:
                with factory.begin() as session:
                    session.execute(text("SET LOCAL lock_timeout = '500ms'"))

                    session.execute(text("SET LOCAL statement_timeout = '2s'"))

                    renewed = renew_lease(
                        session,
                        claim,
                        lease_seconds=lease_seconds,
                    )

                if not renewed:
                    lost.set()
                    return

            except Exception:
                # Fail closed without exposing database diagnostics.
                lost.set()
                return

    thread = Thread(
        target=heartbeat,
        name=f"embedding-heartbeat-{claim.job_id}",
        daemon=False,
    )

    thread.start()

    try:
        yield lost
    finally:
        stop.set()
        thread.join(timeout=5.0)
