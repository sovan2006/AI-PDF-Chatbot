import re
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace

import pytest
from pydantic import ValidationError

from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.settings import EmbeddingSettings


def test_profile_dimensions():
    assert EMBEDDING_PROFILE.dimensions == 384


def test_profile_token_limits():
    assert EMBEDDING_PROFILE.max_tokens == 512
    assert EMBEDDING_PROFILE.segment_token_budget == 448
    assert EMBEDDING_PROFILE.segment_overlap_tokens == 32


def test_profile_revision():
    assert re.fullmatch(
        r"[0-9a-f]{40}",
        EMBEDDING_PROFILE.model_revision,
    )


def test_profile_id():
    assert re.fullmatch(
        r"[0-9a-f]{64}",
        EMBEDDING_PROFILE.profile_id,
    )


def test_profile_id_deterministic():
    assert replace(EMBEDDING_PROFILE).profile_id == EMBEDDING_PROFILE.profile_id


@pytest.mark.parametrize(
    "changes",
    [
        {"pipeline_version": 2},
        {"model_revision": "b" * 40},
        {"segment_token_budget": 400},
        {"segment_overlap_tokens": 16},
        {"normalize": False},
    ],
)
def test_profile_change_changes_id(changes):
    updated = replace(EMBEDDING_PROFILE, **changes)

    assert updated.profile_id != EMBEDDING_PROFILE.profile_id


def test_profile_is_immutable():
    with pytest.raises(FrozenInstanceError):
        EMBEDDING_PROFILE.pipeline_version = 2


def test_database_values():
    values = EMBEDDING_PROFILE.database_values()

    assert values["dimensions"] == 384
    assert values["max_tokens"] == 512
    assert values["profile_id"] == EMBEDDING_PROFILE.profile_id

    assert set(values) == {
        "profile_id",
        "model_id",
        "model_revision",
        "pipeline_version",
        "dimensions",
        "max_tokens",
    }


@pytest.fixture(autouse=True)
def clean_embedding_environment(monkeypatch):
    for name in (
        "ENABLED",
        "DEVICE",
        "BATCH_SIZE",
        "CPU_THREADS",
        "CACHE_DIR",
    ):
        monkeypatch.delenv(
            f"DOCUMIND_EMBEDDING_{name}",
            raising=False,
        )


def test_default_settings():
    settings = EmbeddingSettings(_env_file=None)

    assert settings.enabled is False
    assert settings.device == "cpu"
    assert settings.batch_size == 4
    assert settings.cpu_threads == 4
    assert settings.cache_dir.name == "huggingface"


@pytest.mark.parametrize(
    "values",
    [
        {"batch_size": 0},
        {"batch_size": 17},
        {"cpu_threads": 0},
        {"cpu_threads": 9},
        {"device": "cuda"},
        {"device": "mps"},
    ],
)
def test_invalid_settings(values):
    with pytest.raises(ValidationError):
        EmbeddingSettings(_env_file=None, **values)


def test_settings_environment(monkeypatch):
    monkeypatch.setenv("DOCUMIND_EMBEDDING_ENABLED", "true")

    monkeypatch.setenv("DOCUMIND_EMBEDDING_BATCH_SIZE", "2")

    settings = EmbeddingSettings(_env_file=None)

    assert settings.enabled is True
    assert settings.batch_size == 2


def test_profile_import_does_not_load_ml_runtime():
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import app.embeddings.profile; "
                "import app.embeddings.settings; "
                "assert 'torch' not in sys.modules; "
                "assert 'transformers' not in sys.modules"
            ),
        ],
        check=True,
        capture_output=True,
    )
