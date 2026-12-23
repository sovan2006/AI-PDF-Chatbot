import json
from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.maintenance import backfill_chunks as cli
from app.services.chunk_backfill import BackfillResult


@pytest.fixture
def cli_context(monkeypatch):
    engine = Mock()
    session = Mock()
    factory = Mock()

    factory.begin.return_value = nullcontext(session)

    backfill = Mock(
        return_value=BackfillResult(
            scanned=1,
            eligible=1,
            chunks_planned=2,
        )
    )

    monkeypatch.setattr(
        cli,
        "DatabaseSettings",
        Mock(return_value=object()),
    )

    monkeypatch.setattr(
        cli,
        "build_engine",
        Mock(return_value=engine),
    )

    monkeypatch.setattr(
        cli,
        "build_session_factory",
        Mock(return_value=factory),
    )

    monkeypatch.setattr(
        cli,
        "backfill_chunks",
        backfill,
    )

    return engine, session, backfill


def test_cli_dry_run(cli_context, capsys):
    engine, session, backfill = cli_context

    assert cli.main(["--all-workspaces"]) == 0

    backfill.assert_called_once_with(
        session,
        workspace_id=None,
        limit=10,
        after_document_id=None,
        dry_run=True,
    )

    output = json.loads(capsys.readouterr().out)

    assert output["mode"] == "dry_run"
    assert output["chunks_planned"] == 2

    engine.dispose.assert_called_once()


def test_cli_workspace_apply(cli_context, capsys):
    engine, session, backfill = cli_context

    workspace_id = uuid4()
    cursor = uuid4()

    assert (
        cli.main(
            [
                "--workspace-id",
                str(workspace_id),
                "--after-document-id",
                str(cursor),
                "--limit",
                "5",
                "--apply",
            ]
        )
        == 0
    )

    backfill.assert_called_once_with(
        session,
        workspace_id=workspace_id,
        limit=5,
        after_document_id=cursor,
        dry_run=False,
    )

    output = json.loads(capsys.readouterr().out)

    assert output["mode"] == "apply"

    engine.dispose.assert_called_once()


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--all-workspaces", "--limit", "0"],
        ["--all-workspaces", "--limit", "101"],
        ["--workspace-id", "bad-uuid"],
        [
            "--all-workspaces",
            "--workspace-id",
            str(uuid4()),
        ],
    ],
)
def test_cli_invalid_arguments(arguments):
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2


def test_cli_database_failure(cli_context, capsys):
    engine, _, backfill = cli_context

    backfill.side_effect = SQLAlchemyError("Simulated database failure")

    assert cli.main(["--all-workspaces"]) == 1

    output = capsys.readouterr()

    assert "Chunk backfill failed" in output.err

    assert "Simulated database failure" not in output.err

    engine.dispose.assert_called_once()
