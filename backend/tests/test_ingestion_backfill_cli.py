import json
from unittest.mock import MagicMock

import pytest

from app.core.config import Settings
from app.db.settings import DatabaseSettings
from app.maintenance import backfill_ingestion
from app.services.ingestion_backfill import BackfillResult


@pytest.mark.parametrize(
    "args",
    [
        ["--apply", "--all-workspaces"],
        ["--apply", "--confirm-offline"],
        ["--limit", "0"],
        ["--limit", "501"],
    ],
)
def test_invalid_arguments(args):
    with pytest.raises(SystemExit) as exc:
        backfill_ingestion.main(args)

    assert exc.value.code == 2


def test_production_environment_blocked(monkeypatch):
    monkeypatch.setattr(
        backfill_ingestion,
        "Settings",
        lambda: Settings(
            environment="production",
            _env_file=None,
        ),
    )

    assert backfill_ingestion.main([]) == 1


def test_remote_database_blocked(monkeypatch):
    monkeypatch.setattr(
        backfill_ingestion,
        "Settings",
        lambda: Settings(
            environment="development",
            _env_file=None,
        ),
    )

    monkeypatch.setattr(
        backfill_ingestion,
        "DatabaseSettings",
        lambda: DatabaseSettings(
            database_url=(
                "postgresql+psycopg://documind_app:placeholder"
                "@database.example.com/documind"
            ),
            _env_file=None,
        ),
    )

    assert backfill_ingestion.main([]) == 1


@pytest.mark.parametrize("apply", [False, True])
def test_cli_execution(monkeypatch, capsys, apply):
    engine = MagicMock()
    factory = MagicMock()
    session = factory.begin.return_value.__enter__.return_value

    monkeypatch.setattr(
        backfill_ingestion,
        "Settings",
        lambda: Settings(
            environment="testing",
            _env_file=None,
        ),
    )

    monkeypatch.setattr(
        backfill_ingestion,
        "DatabaseSettings",
        lambda: DatabaseSettings(
            database_url=(
                "postgresql+psycopg://documind_app:placeholder@127.0.0.1:5433/documind"
            ),
            _env_file=None,
        ),
    )

    monkeypatch.setattr(
        backfill_ingestion,
        "build_engine",
        lambda settings: engine,
    )

    monkeypatch.setattr(
        backfill_ingestion,
        "build_session_factory",
        lambda engine: factory,
    )

    service = MagicMock(
        return_value=BackfillResult(
            selected=1,
            enqueued=int(apply),
            skipped=0,
            remaining=int(not apply),
        )
    )

    monkeypatch.setattr(
        backfill_ingestion,
        "backfill_jobs",
        service,
    )

    args = []

    if apply:
        args = [
            "--apply",
            "--confirm-offline",
            "--all-workspaces",
        ]

    assert backfill_ingestion.main(args) == 0

    output = json.loads(capsys.readouterr().out)

    assert output["mode"] == ("apply" if apply else "dry-run")

    service.assert_called_once_with(
        session,
        workspace_id=None,
        apply=apply,
        limit=100,
    )

    engine.dispose.assert_called_once()
