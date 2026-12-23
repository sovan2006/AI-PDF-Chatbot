import pytest

from app.maintenance.reconcile import main


@pytest.mark.parametrize(
    "arguments",
    [
        ["--apply"],
        ["--apply", "--confirm-offline"],
        ["--limit", "0"],
        ["--limit", "501"],
        ["--min-age-minutes", "0"],
        ["--workspace-id", "invalid-uuid"],
    ],
)
def test_reconciliation_cli_rejects_unsafe_arguments(arguments):
    with pytest.raises(SystemExit) as error:
        main(arguments)

    assert error.value.code == 2


@pytest.fixture
def reconciliation_cli(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from app.maintenance import reconcile

    settings = SimpleNamespace(environment="testing")

    storage_settings = SimpleNamespace(
        storage_backend="local",
        storage_max_bytes=25 * 1024 * 1024,
    )

    engine = MagicMock()
    factory = MagicMock()
    storage = MagicMock()
    run = MagicMock(return_value=[])

    monkeypatch.setattr(
        reconcile,
        "Settings",
        lambda: settings,
    )

    monkeypatch.setattr(
        reconcile,
        "StorageSettings",
        lambda: storage_settings,
    )

    monkeypatch.setattr(
        reconcile,
        "DatabaseSettings",
        lambda: object(),
    )

    monkeypatch.setattr(
        reconcile,
        "build_engine",
        MagicMock(return_value=engine),
    )

    monkeypatch.setattr(
        reconcile,
        "build_session_factory",
        MagicMock(return_value=factory),
    )

    build_storage = MagicMock(return_value=storage)

    monkeypatch.setattr(
        reconcile,
        "build_storage",
        build_storage,
    )

    monkeypatch.setattr(
        reconcile,
        "reconcile_documents",
        run,
    )

    return SimpleNamespace(
        settings=settings,
        storage_settings=storage_settings,
        engine=engine,
        factory=factory,
        storage=storage,
        build_storage=build_storage,
        run=run,
    )


def test_cli_dry_run_execution(reconciliation_cli, capsys):
    cli = reconciliation_cli

    assert main([]) == 0

    cli.build_storage.assert_not_called()
    cli.engine.dispose.assert_called_once()

    assert cli.run.call_args.kwargs["apply"] is False
    assert '"mode": "dry-run"' in capsys.readouterr().out


def test_cli_apply_execution(reconciliation_cli, capsys):
    cli = reconciliation_cli

    assert (
        main(
            [
                "--apply",
                "--confirm-offline",
                "--all-workspaces",
            ]
        )
        == 0
    )

    cli.build_storage.assert_called_once()
    cli.engine.dispose.assert_called_once()

    assert cli.run.call_args.kwargs["apply"] is True
    assert '"mode": "apply"' in capsys.readouterr().out


def test_cli_deferred_result(reconciliation_cli):
    from uuid import uuid4

    from app.services.reconciliation import ReconciliationResult

    cli = reconciliation_cli

    cli.run.return_value = [
        ReconciliationResult(
            document_id=uuid4(),
            workspace_id=uuid4(),
            previous_status="pending",
            action="deferred",
        )
    ]

    assert (
        main(
            [
                "--apply",
                "--confirm-offline",
                "--all-workspaces",
            ]
        )
        == 1
    )

    cli.engine.dispose.assert_called_once()


def test_cli_blocks_production(reconciliation_cli):
    cli = reconciliation_cli

    cli.settings.environment = "production"

    assert main([]) == 1

    cli.run.assert_not_called()
    cli.build_storage.assert_not_called()


def test_cli_blocks_s3_apply(reconciliation_cli):
    cli = reconciliation_cli

    cli.storage_settings.storage_backend = "s3"

    assert (
        main(
            [
                "--apply",
                "--confirm-offline",
                "--all-workspaces",
            ]
        )
        == 1
    )

    cli.run.assert_not_called()
    cli.build_storage.assert_not_called()


def test_cli_sanitizes_exceptions(reconciliation_cli, capsys):
    cli = reconciliation_cli

    cli.run.side_effect = RuntimeError("sensitive internal diagnostic")

    assert main([]) == 1

    output = capsys.readouterr()

    assert "RuntimeError" in output.err
    assert "sensitive internal diagnostic" not in output.err

    cli.engine.dispose.assert_called_once()
