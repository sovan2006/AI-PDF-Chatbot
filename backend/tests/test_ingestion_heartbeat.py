from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services.ingestion_queue import JobClaim
from app.workers import heartbeat
from app.workers.heartbeat import (
    LeaseHeartbeat,
    recover_expired_jobs,
    renew_claim,
)


class FakeFactory:
    def __init__(self):
        self.session = Mock()
        self.commits = 0

    @contextmanager
    def begin(self):
        yield self.session
        self.commits += 1


@pytest.fixture
def claim():
    return JobClaim(
        job_id=uuid4(),
        document_id=uuid4(),
        workspace_id=uuid4(),
        lease_token=uuid4(),
        lease_expires_at=datetime.now(timezone.utc),
        attempt=1,
        max_attempts=3,
    )


def test_renew_claim_commits(monkeypatch, claim):
    factory = FakeFactory()

    renew = Mock(return_value=True)

    monkeypatch.setattr(heartbeat, "renew_lease", renew)

    assert renew_claim(
        factory,
        claim,
        lease_seconds=120,
    )

    renew.assert_called_once_with(
        factory.session,
        claim,
        lease_seconds=120,
    )

    assert factory.commits == 1
    assert factory.session.execute.call_count == 2


def test_heartbeat_renews(monkeypatch, claim):
    renewed = Event()

    def renew(*args, **kwargs):
        renewed.set()
        return True

    monkeypatch.setattr(heartbeat, "renew_claim", renew)

    with LeaseHeartbeat(
        FakeFactory(),
        claim,
        lease_seconds=120,
        interval_seconds=0.01,
    ) as controller:
        assert renewed.wait(2)

    assert not controller.lost


@pytest.mark.parametrize(
    "failure_type",
    ["rejected", "exception"],
)
def test_heartbeat_detects_lease_loss(
    monkeypatch,
    claim,
    failure_type,
):
    called = Event()

    def renew(*args, **kwargs):
        called.set()

        if failure_type == "exception":
            raise RuntimeError("Database unavailable")

        return False

    monkeypatch.setattr(heartbeat, "renew_claim", renew)

    with LeaseHeartbeat(
        FakeFactory(),
        claim,
        lease_seconds=120,
        interval_seconds=0.01,
    ) as controller:
        assert called.wait(2)

    assert controller.lost


def test_heartbeat_stops_without_renewal(monkeypatch, claim):
    renew = Mock()

    monkeypatch.setattr(heartbeat, "renew_claim", renew)

    with LeaseHeartbeat(
        FakeFactory(),
        claim,
        lease_seconds=120,
    ) as controller:
        pass

    assert not controller.lost

    renew.assert_not_called()


def test_heartbeat_join_timeout(monkeypatch, claim):
    started = Event()
    release = Event()

    def renew(*args, **kwargs):
        started.set()
        release.wait(5)
        return True

    monkeypatch.setattr(heartbeat, "renew_claim", renew)

    controller = LeaseHeartbeat(
        FakeFactory(),
        claim,
        lease_seconds=120,
        interval_seconds=0.01,
        join_timeout_seconds=0.05,
    )

    try:
        with controller:
            assert started.wait(2)

        assert controller.lost

    finally:
        release.set()
        controller._thread.join(timeout=2)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lease_seconds": 0},
        {"lease_seconds": True},
        {"lease_seconds": 3601},
        {"interval_seconds": 0},
        {"interval_seconds": 120},
        {"join_timeout_seconds": 0},
    ],
)
def test_invalid_heartbeat_configuration(claim, kwargs):
    options = {"lease_seconds": 120}
    options.update(kwargs)

    with pytest.raises(ValueError):
        LeaseHeartbeat(
            FakeFactory(),
            claim,
            **options,
        )


def test_expired_job_recovery(monkeypatch):
    factory = FakeFactory()

    recover = Mock(
        side_effect=[
            uuid4(),
            uuid4(),
            None,
        ]
    )

    monkeypatch.setattr(
        heartbeat,
        "recover_expired_job",
        recover,
    )

    count = recover_expired_jobs(
        factory,
        limit=10,
    )

    assert count == 2
    assert factory.commits == 3


def test_expired_job_recovery_limit(monkeypatch):
    factory = FakeFactory()

    recover = Mock(return_value=uuid4())

    monkeypatch.setattr(
        heartbeat,
        "recover_expired_job",
        recover,
    )

    count = recover_expired_jobs(
        factory,
        limit=2,
    )

    assert count == 2
    assert recover.call_count == 2
    assert factory.commits == 2


@pytest.mark.parametrize("limit", [0, 101, True])
def test_invalid_recovery_limit(limit):
    with pytest.raises(ValueError):
        recover_expired_jobs(
            FakeFactory(),
            limit=limit,
        )
