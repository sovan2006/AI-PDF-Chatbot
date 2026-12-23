import signal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_embedding_worker_cli import runtime as runtime

from app.maintenance import embedding_worker as cli


def test_stop_before_iteration(runtime):
    assert (
        cli.main(
            ["--all-workspaces", "--watch"],
            stop_requested=lambda: True,
        )
        == 0
    )

    runtime.enqueue_next_missing_job.assert_not_called()
    runtime.run_one.assert_not_called()
    runtime.database.dispose.assert_called_once()


def test_stop_after_scheduling(runtime):
    stopping = False

    def schedule(*args, **kwargs):
        nonlocal stopping
        stopping = True
        return uuid4()

    runtime.enqueue_next_missing_job.side_effect = schedule

    assert (
        cli.main(
            ["--all-workspaces", "--watch"],
            stop_requested=lambda: stopping,
        )
        == 0
    )

    runtime.enqueue_next_missing_job.assert_called_once()
    runtime.run_one.assert_not_called()
    runtime.database.dispose.assert_called_once()


def test_finish_active_iteration(runtime):
    stopping = False

    def work(*args, **kwargs):
        nonlocal stopping
        stopping = True
        return runtime.result

    runtime.run_one.side_effect = work

    assert (
        cli.main(
            ["--all-workspaces", "--watch"],
            stop_requested=lambda: stopping,
        )
        == 0
    )

    runtime.run_one.assert_called_once()
    runtime.database.dispose.assert_called_once()


def test_stop_during_idle_poll(runtime):
    stopping = False

    runtime.result.status = "idle"

    def wait(seconds):
        nonlocal stopping
        stopping = True

    wait_for_poll = Mock(side_effect=wait)

    assert (
        cli.main(
            [
                "--all-workspaces",
                "--watch",
                "--poll-seconds",
                "10",
            ],
            stop_requested=lambda: stopping,
            wait_for_poll=wait_for_poll,
        )
        == 0
    )

    wait_for_poll.assert_called_once_with(10.0)

    runtime.run_one.assert_called_once()
    runtime.database.dispose.assert_called_once()


@pytest.mark.parametrize(
    "shutdown_signal",
    [signal.SIGINT, signal.SIGTERM],
)
def test_signal_handler_requests_shutdown(
    monkeypatch,
    shutdown_signal,
):
    handlers = {
        signal.SIGINT: signal.SIG_DFL,
        signal.SIGTERM: signal.SIG_DFL,
    }

    def install(signum, handler):
        previous = handlers[signum]
        handlers[signum] = handler
        return previous

    monkeypatch.setattr(cli.signal, "signal", install)

    def main(argv, *, stop_requested, wait_for_poll):
        assert not stop_requested()

        handlers[shutdown_signal](shutdown_signal, None)

        assert stop_requested()

        wait_for_poll(60)

        return 0

    monkeypatch.setattr(cli, "main", main)

    assert cli.run_cli(["--all-workspaces"]) == 0

    assert handlers[signal.SIGINT] == signal.SIG_DFL
    assert handlers[signal.SIGTERM] == signal.SIG_DFL
