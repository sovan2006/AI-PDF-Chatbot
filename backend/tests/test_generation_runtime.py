from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from pydantic import ValidationError

import app.generation.runtime as runtime
from app.generation.engine import GenerationUnavailableError
from app.generation.provider import (
    GenerationPrompt,
    ProviderRequest,
)
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
    _DeadlineProvider,
)
from app.generation.settings import GenerationSettings
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)


class FakeProvider:
    def __init__(self, callback=None):
        self.calls = []
        self.callback = callback

    def count_input_tokens(self, request):
        self.calls.append(request)

        if self.callback:
            self.callback()

        return 100

    def generate(self, request):
        self.calls.append(request)

        if self.callback:
            self.callback()

        return '{"status":"insufficient_evidence","claims":[]}'


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def provider_request():
    return ProviderRequest(
        prompt=GenerationPrompt(
            system="Synthetic test",
            user="{}",
        ),
        output_schema={},
        max_output_tokens=64,
        timeout_seconds=30,
        max_response_bytes=4096,
    )


@pytest.fixture
def settings():
    return GenerationSettings(
        _env_file=None,
        enabled=True,
        max_output_tokens=512,
    )


@pytest.fixture
def runtime_settings():
    return GenerationRuntimeSettings(
        _env_file=None,
        llama_port=8089,
        context_window_tokens=4096,
        safety_margin_tokens=128,
        request_timeout_seconds=30,
    )


def abstention():
    return GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )


def test_runtime_settings(runtime_settings):
    assert runtime_settings.llama_port == 8089
    assert runtime_settings.context_window_tokens == 4096
    assert runtime_settings.safety_margin_tokens == 128


@pytest.mark.parametrize(
    "field,value",
    [
        ("llama_port", 0),
        ("llama_port", 65536),
        ("context_window_tokens", 255),
        ("context_window_tokens", 32769),
        ("safety_margin_tokens", 0),
        ("safety_margin_tokens", 1025),
        ("request_timeout_seconds", 0),
        ("request_timeout_seconds", 181),
    ],
)
def test_invalid_settings(field, value):
    with pytest.raises(ValidationError):
        GenerationRuntimeSettings(
            _env_file=None,
            **{field: value},
        )


def test_deadline_shared(
    monkeypatch,
    provider_request,
):
    clock = Clock()
    monkeypatch.setattr(runtime, "monotonic", clock)

    provider = FakeProvider()
    bounded = _DeadlineProvider(provider, 10)

    assert bounded.count_input_tokens(provider_request) == 100

    assert provider.calls[0].timeout_seconds == 10

    clock.now = 4

    bounded.generate(provider_request)

    assert provider.calls[1].timeout_seconds == 6
    assert provider_request.timeout_seconds == 30


def test_provider_timeout_cap(
    monkeypatch,
    provider_request,
):
    clock = Clock()
    monkeypatch.setattr(runtime, "monotonic", clock)

    provider = FakeProvider()
    bounded = _DeadlineProvider(provider, 100)

    bounded.generate(provider_request)

    assert provider.calls[0].timeout_seconds == 30


def test_expired_before_call(
    monkeypatch,
    provider_request,
):
    clock = Clock()
    monkeypatch.setattr(runtime, "monotonic", clock)

    provider = FakeProvider()
    bounded = _DeadlineProvider(provider, 0)

    with pytest.raises(
        TimeoutError,
        match="GENERATION_REQUEST_TIMEOUT",
    ):
        bounded.count_input_tokens(provider_request)

    assert not provider.calls


@pytest.mark.parametrize(
    "method",
    ["generate", "count_input_tokens"],
)
def test_expired_after_call(
    monkeypatch,
    provider_request,
    method,
):
    clock = Clock()
    monkeypatch.setattr(runtime, "monotonic", clock)

    def expire():
        clock.now = 11

    provider = FakeProvider(expire)
    bounded = _DeadlineProvider(provider, 10)

    with pytest.raises(TimeoutError):
        getattr(bounded, method)(provider_request)


def test_disabled(settings, runtime_settings):
    service = GenerationRuntime(
        object(),
        settings.model_copy(update={"enabled": False}),
        runtime_settings,
        provider=FakeProvider(),
    )

    with pytest.raises(
        GenerationUnavailableError,
        match="GENERATION_DISABLED",
    ):
        service.answer_authorized(
            None,
            uuid4(),
            GenerationRequest(query="test"),
        )


def test_invalid_context_budget(
    settings,
    runtime_settings,
):
    settings = settings.model_copy(update={"max_output_tokens": 4096})

    with pytest.raises(
        ValueError,
        match="GENERATION_CONTEXT_BUDGET_INVALID",
    ):
        GenerationRuntime(
            object(),
            settings,
            runtime_settings,
            provider=FakeProvider(),
        )


def test_default_provider(
    monkeypatch,
    settings,
    runtime_settings,
):
    observed = {}

    def build_provider(**kwargs):
        observed.update(kwargs)
        return FakeProvider()

    monkeypatch.setattr(
        runtime,
        "LlamaCppProvider",
        build_provider,
    )

    GenerationRuntime(
        object(),
        settings,
        runtime_settings,
    )

    assert observed == {
        "port": 8089,
        "context_window_tokens": 4096,
    }


def test_service_integration(
    monkeypatch,
    settings,
    runtime_settings,
):
    identity = object()
    workspace_id = uuid4()
    request = GenerationRequest(query="test")
    retriever = object()

    class FakeService:
        def __init__(self, received, engine, **kwargs):
            assert received is retriever

            assert kwargs["context_window_tokens"] == 4096
            assert kwargs["safety_margin_tokens"] == 128
            assert callable(kwargs["count_input_tokens"])

        def answer_authorized(self, *args):
            assert args == (
                identity,
                workspace_id,
                request,
            )

            return abstention()

    monkeypatch.setattr(
        runtime,
        "RAGService",
        FakeService,
    )

    service = GenerationRuntime(
        retriever,
        settings,
        runtime_settings,
        provider=FakeProvider(),
    )

    result = service.answer_authorized(
        identity,
        workspace_id,
        request,
    )

    assert result.status == "insufficient_evidence"


def test_capacity_limit(
    monkeypatch,
    settings,
    runtime_settings,
):
    entered = Event()
    release = Event()

    class BlockingService:
        def __init__(self, *args, **kwargs):
            pass

        def answer_authorized(self, *args):
            entered.set()

            assert release.wait(timeout=5)

            return abstention()

    monkeypatch.setattr(
        runtime,
        "RAGService",
        BlockingService,
    )

    service = GenerationRuntime(
        object(),
        settings,
        runtime_settings,
        provider=FakeProvider(),
    )

    args = (
        object(),
        uuid4(),
        GenerationRequest(query="test"),
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            service.answer_authorized,
            *args,
        )

        try:
            assert entered.wait(timeout=5)

            with pytest.raises(
                GenerationUnavailableError,
                match="GENERATION_CAPACITY_EXCEEDED",
            ):
                service.answer_authorized(*args)

        finally:
            release.set()

        assert future.result(timeout=5).status == ("insufficient_evidence")

    assert service.answer_authorized(*args).status == ("insufficient_evidence")


@pytest.mark.parametrize(
    "error,expected",
    [
        (TimeoutError("private detail"), GenerationUnavailableError),
        (RuntimeError("test failure"), RuntimeError),
    ],
)
def test_capacity_released_after_failure(
    monkeypatch,
    settings,
    runtime_settings,
    error,
    expected,
):
    errors = [error]

    class FailingService:
        def __init__(self, *args, **kwargs):
            pass

        def answer_authorized(self, *args):
            if errors:
                raise errors.pop()

            return abstention()

    monkeypatch.setattr(
        runtime,
        "RAGService",
        FailingService,
    )

    service = GenerationRuntime(
        object(),
        settings,
        runtime_settings,
        provider=FakeProvider(),
    )

    args = (
        object(),
        uuid4(),
        GenerationRequest(query="test"),
    )

    with pytest.raises(expected):
        service.answer_authorized(*args)

    assert service.answer_authorized(*args).status == ("insufficient_evidence")
