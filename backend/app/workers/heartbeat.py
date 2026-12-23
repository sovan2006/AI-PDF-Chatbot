from threading import Event, Thread
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.services.ingestion_queue import (
    JobClaim,
    recover_expired_job,
    renew_lease,
)


def configure_short_transaction(
    session: Session,
) -> None:
    session.execute(text("SET LOCAL lock_timeout = '2s'"))

    session.execute(text("SET LOCAL statement_timeout = '5s'"))


def renew_claim(
    session_factory: sessionmaker[Session],
    claim: JobClaim,
    *,
    lease_seconds: int,
) -> bool:
    """Renew using an independent committed transaction."""

    with session_factory.begin() as session:
        configure_short_transaction(session)

        return renew_lease(
            session,
            claim,
            lease_seconds=lease_seconds,
        )


class LeaseHeartbeat:
    """Single-use background lease renewal controller."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        claim: JobClaim,
        *,
        lease_seconds: int = 600,
        interval_seconds: float | None = None,
        join_timeout_seconds: float = 10,
    ):
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
            raise ValueError("Invalid heartbeat lease")

        interval = (
            min(30.0, lease_seconds / 3)
            if interval_seconds is None
            else interval_seconds
        )

        if not 0 < interval <= lease_seconds / 2:
            raise ValueError("Invalid heartbeat interval")

        if not 0 < join_timeout_seconds <= 60:
            raise ValueError("Invalid heartbeat join timeout")

        self._session_factory = session_factory
        self._claim = claim
        self._lease_seconds = lease_seconds
        self._interval = interval
        self._join_timeout = join_timeout_seconds

        self._stop = Event()
        self._lost = Event()

        self._thread = Thread(
            target=self._run,
            name="documind-ingestion-heartbeat",
            daemon=True,
        )

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                renewed = renew_claim(
                    self._session_factory,
                    self._claim,
                    lease_seconds=self._lease_seconds,
                )

            except Exception:
                self._lost.set()
                return

            if not renewed:
                self._lost.set()
                return

    def __enter__(self) -> "LeaseHeartbeat":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()

        self._thread.join(
            timeout=self._join_timeout,
        )

        if self._thread.is_alive():
            self._lost.set()


def recover_expired_jobs(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: UUID | None = None,
    limit: int = 100,
) -> int:
    """Recover expired jobs in bounded separate transactions."""

    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid recovery limit")

    recovered = 0

    for _ in range(limit):
        with session_factory.begin() as session:
            configure_short_transaction(session)

            job_id = recover_expired_job(
                session,
                workspace_id=workspace_id,
            )

        if job_id is None:
            break

        recovered += 1

    return recovered
