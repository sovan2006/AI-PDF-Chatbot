import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from app.embeddings.profile import EMBEDDING_PROFILE
from app.maintenance import embedding_worker as cli


@pytest.fixture
def runtime(monkeypatch):
    settings = SimpleNamespace(enabled=True)

    engine = SimpleNamespace(
        profile=EMBEDDING_PROFILE,
    )

    database = Mock()
    factory = MagicMock()

    session = factory.begin.return_value.__enter__.return_value

    result = SimpleNamespace(
        status="succeeded",
        recovered_job_id=None,
        segment_count=2,
        error_code=None,
    )

    dependencies = {
        "EmbeddingSettings": Mock(return_value=settings),
        "DatabaseSettings": Mock(return_value=object()),
        "load_embedding_engine": Mock(return_value=engine),
        "build_engine": Mock(return_value=database),
        "build_session_factory": Mock(return_value=factory),
        "register_profile": Mock(),
        "enqueue_next_missing_job": Mock(return_value=uuid4()),
        "run_one": Mock(return_value=result),
    }

    for name, dependency in dependencies.items():
        monkeypatch.setattr(cli, name, dependency)

    return SimpleNamespace(
        **dependencies,
        settings=settings,
        engine=engine,
        database=database,
        factory=factory,
        session=session,
        result=result,
    )


def test_worker_single_iteration(runtime, capsys):
    workspace_id = uuid4()

    assert (
        cli.main(
            [
                "--workspace-id",
                str(workspace_id),
            ]
        )
        == 0
    )

    runtime.load_embedding_engine.assert_called_once_with(runtime.settings)

    runtime.register_profile.assert_called_once_with(
        runtime.session,
        EMBEDDING_PROFILE,
    )

    runtime.enqueue_next_missing_job.assert_called_once_with(
        runtime.session,
        EMBEDDING_PROFILE.profile_id,
        workspace_id=workspace_id,
        max_attempts=3,
    )

    runtime.run_one.assert_called_once_with(
        runtime.factory,
        runtime.engine,
        workspace_id=workspace_id,
        lease_seconds=120,
    )

    output = json.loads(capsys.readouterr().out)

    assert output["status"] == "succeeded"
    assert output["scheduled"] is True
    assert output["segment_count"] == 2

    runtime.database.dispose.assert_called_once()


def test_worker_disabled(runtime, capsys):
    runtime.settings.enabled = False

    assert cli.main(["--all-workspaces"]) == 1

    runtime.load_embedding_engine.assert_not_called()
    runtime.build_engine.assert_not_called()

    assert "disabled" in capsys.readouterr().err


def test_worker_explicit_all_workspaces(runtime):
    assert cli.main(["--all-workspaces"]) == 0

    assert runtime.run_one.call_args.kwargs["workspace_id"] is None


def test_worker_existing_jobs_only(runtime):
    assert (
        cli.main(
            [
                "--all-workspaces",
                "--existing-jobs-only",
            ]
        )
        == 0
    )

    runtime.enqueue_next_missing_job.assert_not_called()
    runtime.run_one.assert_called_once()


def test_worker_custom_configuration(runtime):
    assert (
        cli.main(
            [
                "--all-workspaces",
                "--lease-seconds",
                "240",
                "--max-attempts",
                "5",
            ]
        )
        == 0
    )

    assert runtime.run_one.call_args.kwargs["lease_seconds"] == 240

    assert runtime.enqueue_next_missing_job.call_args.kwargs["max_attempts"] == 5


def test_worker_idle(runtime, capsys):
    runtime.result.status = "idle"
    runtime.result.segment_count = 0
    runtime.enqueue_next_missing_job.return_value = None

    assert cli.main(["--all-workspaces"]) == 0

    output = json.loads(capsys.readouterr().out)

    assert output["status"] == "idle"
    assert output["scheduled"] is False


def test_watch_sleeps_when_idle(runtime, monkeypatch, capsys):
    runtime.result.status = "idle"
    runtime.result.segment_count = 0
    runtime.enqueue_next_missing_job.return_value = None

    sleeper = Mock(side_effect=KeyboardInterrupt)

    monkeypatch.setattr(cli.time, "sleep", sleeper)

    assert (
        cli.main(
            [
                "--all-workspaces",
                "--watch",
                "--poll-seconds",
                "0.5",
            ]
        )
        == 0
    )

    sleeper.assert_called_once_with(0.5)

    runtime.database.dispose.assert_called_once()

    assert "stopped" in capsys.readouterr().out


def test_worker_model_failure_is_sanitized(runtime, capsys):
    runtime.load_embedding_engine.side_effect = RuntimeError(
        "sensitive diagnostic information"
    )

    assert cli.main(["--all-workspaces"]) == 1

    output = capsys.readouterr().err

    assert "model_initialization" in output
    assert "sensitive diagnostic information" not in output

    runtime.build_engine.assert_not_called()


@pytest.mark.parametrize("status", ["failed", "lease_lost"])
def test_worker_single_shot_failure_exit_code(runtime, status):
    runtime.result.status = status

    assert cli.main(["--all-workspaces"]) == 1


def test_worker_failure_disposes_database(runtime, capsys):
    runtime.run_one.side_effect = RuntimeError("sensitive diagnostic information")

    assert cli.main(["--all-workspaces"]) == 1

    output = capsys.readouterr().err

    assert "worker_execution" in output
    assert "RuntimeError" in output
    assert "sensitive diagnostic information" not in output

    runtime.database.dispose.assert_called_once()


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--workspace-id", "invalid"],
        ["--all-workspaces", "--lease-seconds", "0"],
        ["--all-workspaces", "--lease-seconds", "3601"],
        ["--all-workspaces", "--poll-seconds", "0"],
        ["--all-workspaces", "--poll-seconds", "nan"],
        ["--all-workspaces", "--poll-seconds", "61"],
        ["--all-workspaces", "--max-attempts", "0"],
        ["--all-workspaces", "--max-attempts", "11"],
        [
            "--all-workspaces",
            "--workspace-id",
            str(uuid4()),
        ],
    ],
)
def test_invalid_arguments(runtime, arguments):
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2

    runtime.load_embedding_engine.assert_not_called()
    runtime.build_engine.assert_not_called()
