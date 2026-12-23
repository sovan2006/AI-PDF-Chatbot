import json
import signal
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.workers import cli
from app.workers.ingestion import WorkerResult


def test_parse_once():
    options = cli.parse_args(["--once"])

    assert options.once is True
    assert options.poll_seconds == 2.0
    assert options.lease_seconds == 600


def test_parse_continuous():
    workspace_id = uuid4()

    options = cli.parse_args(
        [
            "--continuous",
            "--workspace-id",
            str(workspace_id),
            "--poll-seconds",
            "3",
            "--lease-seconds",
            "120",
        ]
    )

    assert not options.once
    assert options.workspace_id == workspace_id
    assert options.poll_seconds == 3
    assert options.lease_seconds == 120


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--once", "--continuous"],
        ["--once", "--poll-seconds", "0"],
        ["--once", "--lease-seconds", "29"],
        ["--once", "--recovery-interval", "0"],
        ["--once", "--recovery-limit", "101"],
    ],
)
def test_invalid_cli_arguments(args):
    with pytest.raises(SystemExit) as error:
        cli.parse_args(args)

    assert error.value.code == 2


@pytest.fixture
def loop_context(monkeypatch):
    recover = Mock(return_value=0)
    run = Mock(return_value=WorkerResult(status="idle"))
    log = Mock()

    monkeypatch.setattr(cli, "recover_expired_jobs", recover)

    monkeypatch.setattr(cli, "run_once", run)

    monkeypatch.setattr(cli, "emit_event", log)

    return recover, run, log


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [
        ("idle", 0),
        ("succeeded", 0),
        ("failed", 1),
        ("retry_queued", 1),
        ("lease_lost", 1),
    ],
)
def test_once_mode(
    loop_context,
    status,
    exit_code,
):
    recover, run, _ = loop_context

    run.return_value = WorkerResult(status=status)

    result = cli.run_loop(
        Mock(),
        Mock(),
        cli.WorkerOptions(once=True),
        Event(),
    )

    assert result == exit_code

    recover.assert_called_once()
    run.assert_called_once()


def test_shutdown_after_recovery(loop_context):
    recover, run, _ = loop_context
    stop = Event()

    def recover_and_stop(*args, **kwargs):
        stop.set()
        return 0

    recover.side_effect = recover_and_stop

    assert (
        cli.run_loop(
            Mock(),
            Mock(),
            cli.WorkerOptions(once=False),
            stop,
        )
        == 0
    )

    run.assert_not_called()


def test_continuous_idle_wait(
    monkeypatch,
    loop_context,
):
    _, run, _ = loop_context
    stop = Event()

    def wait_and_stop(seconds):
        assert seconds == 2.0
        stop.set()
        return True

    monkeypatch.setattr(stop, "wait", wait_and_stop)

    assert (
        cli.run_loop(
            Mock(),
            Mock(),
            cli.WorkerOptions(once=False),
            stop,
        )
        == 0
    )

    run.assert_called_once()


def test_periodic_recovery(
    monkeypatch,
    loop_context,
):
    recover, run, log = loop_context
    stop = Event()

    recover.return_value = 1

    monkeypatch.setattr(
        cli,
        "monotonic",
        Mock(side_effect=[0, 0, 31, 31]),
    )

    calls = 0

    def process(*args, **kwargs):
        nonlocal calls

        calls += 1

        if calls == 2:
            stop.set()

        return WorkerResult(status="succeeded")

    run.side_effect = process

    assert (
        cli.run_loop(
            Mock(),
            Mock(),
            cli.WorkerOptions(once=False),
            stop,
        )
        == 0
    )

    assert recover.call_count == 2
    assert run.call_count == 2
    assert log.call_count == 4


def test_once_iteration_exception(loop_context):
    recover, run, log = loop_context

    recover.side_effect = RuntimeError("Sensitive exception details")

    assert (
        cli.run_loop(
            Mock(),
            Mock(),
            cli.WorkerOptions(once=True),
            Event(),
        )
        == 1
    )

    run.assert_not_called()

    log.assert_called_once_with(
        "worker_iteration_error",
        error_type="RuntimeError",
    )


def test_continuous_error_backoff(
    monkeypatch,
    loop_context,
):
    recover, _, _ = loop_context
    stop = Event()

    recover.side_effect = RuntimeError("Temporary database error")

    def wait_and_stop(seconds):
        assert seconds == 5.0
        stop.set()
        return True

    monkeypatch.setattr(stop, "wait", wait_and_stop)

    assert (
        cli.run_loop(
            Mock(),
            Mock(),
            cli.WorkerOptions(once=False),
            stop,
        )
        == 0
    )


@pytest.mark.parametrize(
    "startup_failure",
    [False, True],
)
def test_main_resource_cleanup(
    monkeypatch,
    startup_failure,
):
    engine = Mock()

    monkeypatch.setattr(cli, "DatabaseSettings", Mock())

    monkeypatch.setattr(cli, "StorageSettings", Mock())

    monkeypatch.setattr(
        cli,
        "build_engine",
        Mock(return_value=engine),
    )

    monkeypatch.setattr(cli, "build_session_factory", Mock())

    storage = Mock()

    if startup_failure:
        storage.side_effect = RuntimeError("Storage unavailable")

    monkeypatch.setattr(cli, "build_storage", storage)

    loop = Mock(return_value=0)

    monkeypatch.setattr(cli, "run_loop", loop)

    handler = Mock(return_value=signal.SIG_DFL)

    monkeypatch.setattr(cli.signal, "signal", handler)

    monkeypatch.setattr(cli, "emit_event", Mock())

    result = cli.main(["--once"])

    assert result == (1 if startup_failure else 0)

    engine.dispose.assert_called_once()

    assert handler.call_count == 4

    if startup_failure:
        loop.assert_not_called()
    else:
        loop.assert_called_once()


def test_structured_logging(capsys):
    cli.emit_event(
        "example",
        status="succeeded",
    )

    event = json.loads(capsys.readouterr().out)

    assert event == {
        "event": "example",
        "status": "succeeded",
    }
