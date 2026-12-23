import sys
from types import SimpleNamespace

import pytest

from app.embeddings.engine import EmbeddingEngineError
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings


class FakeModel:
    def __init__(self, hidden_size):
        self.config = SimpleNamespace(hidden_size=hidden_size)

    def to(self, device):
        assert device == "cpu"
        return self

    def float(self):
        return self

    def eval(self):
        return self


class FakeTokenizer:
    def __init__(self, fast, count, width):
        self.is_fast = fast
        self.count = count
        self.width = width

    def __call__(self, *args, **kwargs):
        return {
            "attention_mask": SimpleNamespace(
                sum=lambda dim: SimpleNamespace(tolist=lambda: [self.count])
            ),
            "input_ids": SimpleNamespace(shape=(1, self.width)),
        }


def install_fake_runtime(
    monkeypatch,
    tmp_path,
    *,
    revision=None,
    hidden_size=384,
    fast=True,
    count=3,
    width=3,
    fail_download=False,
):
    calls = {}

    def snapshot_download(**kwargs):
        calls["snapshot"] = kwargs

        if fail_download:
            raise FileNotFoundError("Model cache unavailable")

        return str(tmp_path / (revision or EMBEDDING_PROFILE.model_revision))

    def load_tokenizer(path, **kwargs):
        calls["tokenizer"] = kwargs

        return FakeTokenizer(
            fast,
            count,
            width,
        )

    def load_model(path, **kwargs):
        calls["model"] = kwargs
        return FakeModel(hidden_size)

    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(set_num_threads=lambda count: None),
    )

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=snapshot_download),
    )

    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(
            AutoTokenizer=SimpleNamespace(from_pretrained=load_tokenizer),
            AutoModel=SimpleNamespace(from_pretrained=load_model),
        ),
    )

    return calls


def settings(tmp_path):
    return EmbeddingSettings(
        enabled=True,
        cache_dir=tmp_path,
        _env_file=None,
    )


def test_missing_runtime_dependency(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setitem(sys.modules, "torch", None)

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_RUNTIME_UNAVAILABLE",
    ):
        load_embedding_engine(settings(tmp_path))


def test_missing_model_cache(
    monkeypatch,
    tmp_path,
):
    install_fake_runtime(
        monkeypatch,
        tmp_path,
        fail_download=True,
    )

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_MODEL_LOAD_FAILED",
    ):
        load_embedding_engine(settings(tmp_path))


def test_wrong_model_revision(
    monkeypatch,
    tmp_path,
):
    install_fake_runtime(
        monkeypatch,
        tmp_path,
        revision="wrong-revision",
    )

    with pytest.raises(
        EmbeddingEngineError,
        match="MODEL_REVISION_MISMATCH",
    ):
        load_embedding_engine(settings(tmp_path))


@pytest.mark.parametrize(
    "changes",
    [
        {"hidden_size": 768},
        {"fast": False},
    ],
)
def test_incompatible_model_config(
    monkeypatch,
    tmp_path,
    changes,
):
    install_fake_runtime(
        monkeypatch,
        tmp_path,
        **changes,
    )

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_MODEL_CONFIGURATION_MISMATCH",
    ):
        load_embedding_engine(settings(tmp_path))


def test_offline_loading_flags(
    monkeypatch,
    tmp_path,
):
    calls = install_fake_runtime(
        monkeypatch,
        tmp_path,
    )

    load_embedding_engine(settings(tmp_path))

    assert calls["snapshot"]["local_files_only"] is True
    assert calls["snapshot"]["token"] is False

    assert calls["snapshot"]["revision"] == EMBEDDING_PROFILE.model_revision

    assert calls["model"]["use_safetensors"] is True
    assert calls["model"]["trust_remote_code"] is False

    assert calls["tokenizer"]["local_files_only"] is True
    assert calls["tokenizer"]["trust_remote_code"] is False


def test_runtime_token_count_mismatch(
    monkeypatch,
    tmp_path,
):
    install_fake_runtime(
        monkeypatch,
        tmp_path,
        count=3,
    )

    engine = load_embedding_engine(settings(tmp_path))

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_TOKEN_COUNT_MISMATCH",
    ):
        engine.encoder(("query: test",), (2,))


def test_runtime_token_limit(
    monkeypatch,
    tmp_path,
):
    install_fake_runtime(
        monkeypatch,
        tmp_path,
        count=512,
        width=513,
    )

    engine = load_embedding_engine(settings(tmp_path))

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_TOKEN_LIMIT_EXCEEDED",
    ):
        engine.encoder(("query: test",), (512,))
