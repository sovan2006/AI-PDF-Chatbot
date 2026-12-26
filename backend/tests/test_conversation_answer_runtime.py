"""Conversation integration with the production generation runtime."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from test_conversation_auth import auth_case as auth_case
from test_conversation_auth import create_owned
from test_conversation_reservation import make_request
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_retrieval_dense import QUERY

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.workspace_member import WorkspaceMember
from app.embeddings.profile import EMBEDDING_PROFILE
from app.generation.engine import GenerationUnavailableError
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.settings import GenerationSettings
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.query import RetrievalUnavailableError
from app.retrieval.settings import RetrievalSettings
from app.services.conversation_answer import (
    ConversationAnswerService,
)
from app.services.embedding_worker import register_profile

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="PostgreSQL integration tests disabled",
)


class ControlledEmbedder:
    def __init__(
        self,
        *,
        block_first=False,
        first_error=None,
    ):
        self.calls = []
        self.entered = Event()
        self.release = Event()
        self._lock = Lock()

        self.block_first = block_first
        self.first_error = first_error

    def embed(self, query):
        with self._lock:
            self.calls.append(query)
            first = len(self.calls) == 1

        if first:
            self.entered.set()

            if self.block_first:
                if not self.release.wait(timeout=15):
                    raise TimeoutError("TEST_GATE_TIMEOUT")

            if self.first_error is not None:
                raise self.first_error

        return QUERY

    def count_context_tokens(self, text):
        return max(1, len(text.split()))


class UnexpectedModelProvider:
    """An empty workspace must not invoke the LLM."""

    def __init__(self):
        self.calls = []

    def count_input_tokens(self, request):
        self.calls.append("count")
        raise AssertionError("Unexpected model token counting")

    def generate(self, request):
        self.calls.append("generate")
        raise AssertionError("Unexpected model generation")


def build_shared(
    case,
    *,
    enabled=True,
    block_first=False,
    first_error=None,
):
    auth = case.auth

    with auth.factory.begin() as session:
        register_profile(
            session,
            EMBEDDING_PROFILE,
        )

    embedder = ControlledEmbedder(
        block_first=block_first,
        first_error=first_error,
    )

    provider = UnexpectedModelProvider()

    retriever = HybridRetriever(
        auth.factory,
        RetrievalSettings(
            _env_file=None,
            enabled=True,
        ),
        embedder=embedder,
    )

    runtime = GenerationRuntime(
        retriever,
        GenerationSettings(
            _env_file=None,
            enabled=enabled,
            max_output_tokens=512,
        ),
        GenerationRuntimeSettings(
            _env_file=None,
            context_window_tokens=4096,
            request_timeout_seconds=30,
        ),
        provider=provider,
    )

    return SimpleNamespace(
        runtime=runtime,
        service=ConversationAnswerService(
            auth.factory,
            runtime,
        ),
        embedder=embedder,
        provider=provider,
    )


def submit(case, shared, request):
    return shared.service.submit(
        case.auth.owner,
        case.auth.workspace_id,
        case.conversation_id,
        request,
    )


def standalone(case, shared, request):
    return shared.runtime.answer_authorized(
        case.auth.owner,
        case.auth.workspace_id,
        request.to_generation_request(),
    )


def assert_abstention(result):
    assert result.status == "insufficient_evidence"
    assert result.response is not None
    assert not result.response.claims
    assert result.response.answer is None


def test_actual_runtime_empty_workspace(
    reservation_case,
):
    case = reservation_case
    shared = build_shared(case)
    request = make_request()

    first = submit(case, shared, request)
    second = submit(case, shared, request)

    assert_abstention(first)

    assert first == second
    assert len(shared.embedder.calls) == 1
    assert not shared.provider.calls


def test_actual_runtime_disabled(
    reservation_case,
):
    case = reservation_case

    shared = build_shared(
        case,
        enabled=False,
    )

    result = submit(
        case,
        shared,
        make_request(),
    )

    assert result.status == "failed"
    assert result.error_code == "GENERATION_UNAVAILABLE"
    assert result.response is None
    assert not shared.embedder.calls
    assert not shared.provider.calls


def test_retrieval_failure_releases_runtime_capacity(
    reservation_case,
):
    case = reservation_case

    shared = build_shared(
        case,
        first_error=RetrievalUnavailableError(
            "Synthetic retrieval failure",
        ),
    )

    first = submit(
        case,
        shared,
        make_request(),
    )

    assert first.status == "failed"
    assert first.error_code == "GENERATION_UNAVAILABLE"

    second = submit(
        case,
        shared,
        make_request(),
    )

    assert_abstention(second)

    assert second.sequence_number == (first.sequence_number + 1)

    assert len(shared.embedder.calls) == 2
    assert not shared.provider.calls


@pytest.mark.parametrize(
    "scenario",
    [
        "duplicate",
        "changed_payload",
        "different_request",
        "peer",
    ],
)
def test_concurrent_same_conversation(
    reservation_case,
    scenario,
):
    case = reservation_case

    shared = build_shared(
        case,
        block_first=True,
    )

    request = make_request()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            submit,
            case,
            shared,
            request,
        )

        try:
            assert shared.embedder.entered.wait(timeout=5)

            if scenario == "duplicate":
                replay = submit(
                    case,
                    shared,
                    request,
                )

                assert replay.status == "processing"
                assert replay.response is None

            elif scenario == "changed_payload":
                changed = request.model_copy(
                    update={
                        "query": "Different request payload",
                    },
                )

                with pytest.raises(HTTPException) as error:
                    submit(case, shared, changed)

                assert error.value.status_code == 409

            elif scenario == "different_request":
                with pytest.raises(HTTPException) as error:
                    submit(
                        case,
                        shared,
                        make_request(),
                    )

                assert error.value.status_code == 409

            else:
                with pytest.raises(HTTPException) as error:
                    shared.service.submit(
                        case.auth.peer,
                        case.auth.workspace_id,
                        case.conversation_id,
                        request,
                    )

                assert error.value.status_code == 404

            assert len(shared.embedder.calls) == 1

        finally:
            shared.embedder.release.set()

        first = future.result(timeout=15)

    assert_abstention(first)

    completed_replay = submit(
        case,
        shared,
        request,
    )

    assert completed_replay == first
    assert len(shared.embedder.calls) == 1
    assert not shared.provider.calls


def test_shared_capacity_between_conversations(
    reservation_case,
):
    case = reservation_case
    auth = case.auth

    shared = build_shared(
        case,
        block_first=True,
    )

    other = create_owned(auth)
    busy_request = make_request()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            submit,
            case,
            shared,
            make_request(),
        )

        try:
            assert shared.embedder.entered.wait(timeout=5)

            busy = shared.service.submit(
                auth.owner,
                auth.workspace_id,
                other.id,
                busy_request,
            )

            assert busy.status == "failed"
            assert busy.error_code == "GENERATION_UNAVAILABLE"
            assert busy.response is None
            assert len(shared.embedder.calls) == 1

        finally:
            shared.embedder.release.set()

        first = future.result(timeout=15)

    assert_abstention(first)

    replay = shared.service.submit(
        auth.owner,
        auth.workspace_id,
        other.id,
        busy_request,
    )

    assert replay == busy

    retry = shared.service.submit(
        auth.owner,
        auth.workspace_id,
        other.id,
        make_request(),
    )

    assert_abstention(retry)
    assert len(shared.embedder.calls) == 2
    assert not shared.provider.calls


def test_standalone_generation_shares_capacity(
    reservation_case,
):
    case = reservation_case

    shared = build_shared(
        case,
        block_first=True,
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            submit,
            case,
            shared,
            make_request(),
        )

        try:
            assert shared.embedder.entered.wait(timeout=5)

            with pytest.raises(
                GenerationUnavailableError,
                match="GENERATION_CAPACITY_EXCEEDED",
            ):
                standalone(
                    case,
                    shared,
                    make_request(),
                )

        finally:
            shared.embedder.release.set()

        result = future.result(timeout=15)

    assert_abstention(result)

    direct = standalone(
        case,
        shared,
        make_request(),
    )

    assert direct.status == "insufficient_evidence"
    assert len(shared.embedder.calls) == 2
    assert not shared.provider.calls


def test_conversation_respects_standalone_capacity(
    reservation_case,
):
    case = reservation_case

    shared = build_shared(
        case,
        block_first=True,
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            standalone,
            case,
            shared,
            make_request(),
        )

        try:
            assert shared.embedder.entered.wait(timeout=5)

            result = submit(
                case,
                shared,
                make_request(),
            )

            assert result.status == "failed"
            assert result.error_code == "GENERATION_UNAVAILABLE"

            assert len(shared.embedder.calls) == 1

        finally:
            shared.embedder.release.set()

        first = future.result(timeout=15)

    assert first.status == "insufficient_evidence"

    retry = submit(
        case,
        shared,
        make_request(),
    )

    assert_abstention(retry)
    assert len(shared.embedder.calls) == 2
    assert not shared.provider.calls


def test_revocation_during_actual_retrieval(
    reservation_case,
):
    case = reservation_case
    auth = case.auth

    shared = build_shared(
        case,
        block_first=True,
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            submit,
            case,
            shared,
            make_request(),
        )

        try:
            assert shared.embedder.entered.wait(timeout=5)

            with auth.factory.begin() as session:
                session.execute(
                    delete(WorkspaceMember).where(
                        WorkspaceMember.workspace_id == auth.workspace_id,
                        WorkspaceMember.user_id == auth.owner_id,
                    )
                )

        finally:
            shared.embedder.release.set()

        with pytest.raises(HTTPException) as error:
            future.result(timeout=15)

        assert error.value.status_code in (403, 404)

    with auth.factory.begin() as session:
        turn = session.scalar(
            select(ConversationTurn).where(
                ConversationTurn.workspace_id == auth.workspace_id,
                ConversationTurn.conversation_id == case.conversation_id,
            )
        )

        assert turn.response_payload is None
        assert turn.status == "processing"

    assert not shared.provider.calls
