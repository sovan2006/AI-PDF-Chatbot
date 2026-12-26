from collections.abc import Callable
from functools import partial
from threading import Event, Thread
from time import monotonic
from uuid import UUID

from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_leases import (
    ConversationLeaseService,
)
from app.services.conversation_reservation import (
    TURN_LEASE_SECONDS,
)

DEFAULT_HEARTBEAT_INTERVAL = 30.0
DEFAULT_MAX_DURATION = 300.0
DEFAULT_JOIN_TIMEOUT = 8.0


class ConversationLeaseLost(RuntimeError):
    def __init__(self):
        super().__init__("CONVERSATION_LEASE_LOST")


def _bounded_number(value, maximum):
    return type(value) in (int, float) and 0 < value <= maximum


class ConversationHeartbeat:
    """One-shot, bounded lease heartbeat.

    The caller must check ensure_active() after stopping
    this heartbeat and before finalizing generation.
    """

    def __init__(
        self,
        renew: Callable[[], object],
        *,
        interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL,
        max_duration_seconds: float = DEFAULT_MAX_DURATION,
        join_timeout_seconds: float = DEFAULT_JOIN_TIMEOUT,
    ) -> None:
        if (
            not callable(renew)
            or not _bounded_number(
                interval_seconds,
                TURN_LEASE_SECONDS / 3,
            )
            or not _bounded_number(
                max_duration_seconds,
                600,
            )
            or not _bounded_number(
                join_timeout_seconds,
                10,
            )
        ):
            raise ValueError("INVALID_CONVERSATION_HEARTBEAT_CONFIGURATION")

        self._renew = renew
        self._interval = interval_seconds
        self._max_duration = max_duration_seconds
        self._join_timeout = join_timeout_seconds

        self._stop = Event()
        self._lost = Event()

        self._started = False
        self._deadline = 0.0

        self._thread = Thread(
            target=self._run,
            name="documind-conversation-heartbeat",
            daemon=True,
        )

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    def _renew_once(self) -> bool:
        try:
            self._renew()

        except Exception:
            self._lost.set()
            return False

        return True

    def _run(self) -> None:
        while True:
            remaining = max(
                0,
                self._deadline - monotonic(),
            )

            if self._stop.wait(min(self._interval, remaining)):
                return

            if monotonic() >= self._deadline:
                self._lost.set()
                return

            if not self._renew_once():
                return

    def ensure_active(self) -> None:
        if not self._started or self.lost or monotonic() >= self._deadline:
            raise ConversationLeaseLost()

    def __enter__(self):
        if self._started:
            raise RuntimeError("CONVERSATION_HEARTBEAT_ALREADY_STARTED")

        self._started = True

        self._deadline = monotonic() + self._max_duration

        # Verify the lease before beginning inference.
        if not self._renew_once() or monotonic() >= self._deadline:
            self._lost.set()
            raise ConversationLeaseLost()

        try:
            self._thread.start()

        except RuntimeError:
            self._lost.set()
            raise ConversationLeaseLost() from None

        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._stop.set()

        self._thread.join(timeout=self._join_timeout)

        if self._thread.is_alive() or monotonic() >= self._deadline:
            self._lost.set()


def create_conversation_heartbeat(
    service: ConversationLeaseService,
    identity: AuthenticatedIdentity,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    lease_token: UUID,
    *,
    interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL,
    max_duration_seconds: float = DEFAULT_MAX_DURATION,
    join_timeout_seconds: float = DEFAULT_JOIN_TIMEOUT,
) -> ConversationHeartbeat:
    return ConversationHeartbeat(
        partial(
            service.renew,
            identity,
            workspace_id,
            conversation_id,
            turn_id,
            lease_token,
        ),
        interval_seconds=interval_seconds,
        max_duration_seconds=max_duration_seconds,
        join_timeout_seconds=join_timeout_seconds,
    )
