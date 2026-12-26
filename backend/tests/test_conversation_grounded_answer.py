from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import delete, select
from test_conversation_answer_runtime import build_shared
from test_conversation_auth import auth_case as auth_case
from test_conversation_reservation import make_request
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.db.models.document import Document
from app.services.conversation_history import ConversationHistoryService

QUOTE = "Machine learning improves retrieval."
ACCEPT = '{"verdict":"accept"}'
SELECT = '{"selected_id":1}'
ABSTAIN = '{"selected_id":0}'
REJECT = '{"verdict":"reject"}'


@pytest.fixture
def grounded_case(reservation_case):
    case = reservation_case
    factory = case.auth.factory

    with factory.begin() as session:
        document = create_document(
            session,
            case.auth.workspace_id,
        )

        add_sparse_chunk(session, document, 1, QUOTE)
        document_id = document.id

        empty_document = create_document(
            session,
            case.auth.workspace_id,
        )
        empty_id = empty_document.id

    try:
        shared = build_shared(case)

        yield SimpleNamespace(
            case=case,
            shared=shared,
            factory=factory,
            document_id=document_id,
            empty_id=empty_id,
        )
    finally:
        with factory.begin() as session:
            session.execute(
                delete(Document).where(Document.id.in_([document_id, empty_id]))
            )


def configure_provider(case, monkeypatch, outputs):
    generate = MagicMock(side_effect=outputs)
    count = MagicMock(return_value=100)

    provider_type = type(case.shared.provider)

    monkeypatch.setattr(
        provider_type,
        "generate",
        lambda self, request: generate(request),
    )
    monkeypatch.setattr(
        provider_type,
        "count_input_tokens",
        lambda self, request: count(request),
    )

    return generate, count


def request_for(case, **overrides):
    values = {
        "query": "machine learning retrieval",
        "document_ids": (case.document_id,),
        "top_k": 1,
        "answer_language": "en",
    }
    values.update(overrides)
    return make_request(**values)


def submit(case, request):
    auth = case.case.auth

    return case.shared.service.submit(
        auth.owner,
        auth.workspace_id,
        case.case.conversation_id,
        request,
    )


def history(case, turn_id):
    auth = case.case.auth

    return ConversationHistoryService(case.factory).get(
        auth.owner,
        auth.workspace_id,
        case.case.conversation_id,
        turn_id,
    )


def source_rows(case, turn_id):
    with case.factory() as session:
        rows = session.scalars(
            select(ConversationTurnSource).where(
                ConversationTurnSource.turn_id == turn_id
            )
        ).all()

        return [
            (
                row.document_id,
                row.citation_id,
                row.page_number,
                row.chunk_index,
                row.start_char,
                row.end_char,
            )
            for row in rows
        ]


def delete_source(case):
    with case.factory.begin() as session:
        session.execute(delete(Document).where(Document.id == case.document_id))


def assert_no_sources(case, turn_id):
    assert source_rows(case, turn_id) == []


def test_grounded_answer_persisted(
    grounded_case,
    monkeypatch,
):
    case = grounded_case

    generate, count = configure_provider(
        case,
        monkeypatch,
        [SELECT, ACCEPT],
    )

    request = request_for(case)
    result = submit(case, request)

    assert result.status == "answered"
    assert result.response is not None
    assert result.response.answer == f"{QUOTE} [S1]"

    evidence = result.response.claims[0].evidence[0]

    assert evidence.citation_id == "S1"
    assert evidence.quote == QUOTE

    assert source_rows(case, result.id) == [
        (
            case.document_id,
            "S1",
            1,
            1,
            0,
            len(QUOTE),
        )
    ]

    with case.factory() as session:
        row = session.get(ConversationTurn, result.id)

        assert row.status == "answered"
        assert row.response_payload["status"] == "answered"
        assert row.lease_token is None
        assert row.completed_at is not None

    assert history(case, result.id) == result

    replay = submit(case, request)

    assert replay == result
    assert generate.call_count == 2
    assert count.call_count == 2


@pytest.mark.parametrize(
    "outputs,expected_calls",
    [
        ([ABSTAIN], 1),
        ([SELECT, REJECT], 2),
    ],
)
def test_abstention_persisted(
    grounded_case,
    monkeypatch,
    outputs,
    expected_calls,
):
    case = grounded_case

    generate, _ = configure_provider(
        case,
        monkeypatch,
        outputs,
    )

    request = request_for(case)
    result = submit(case, request)

    assert result.status == "insufficient_evidence"
    assert result.response is not None
    assert result.response.answer is None
    assert not result.response.claims

    assert_no_sources(case, result.id)

    assert history(case, result.id) == result
    assert submit(case, request) == result
    assert generate.call_count == expected_calls


def test_invalid_selection_fails_closed(
    grounded_case,
    monkeypatch,
):
    case = grounded_case

    configure_provider(
        case,
        monkeypatch,
        ['{"selected_id":999}'],
    )

    result = submit(case, request_for(case))

    assert result.status in {
        "failed",
        "insufficient_evidence",
    }

    if result.response is not None:
        assert result.response.answer is None
        assert not result.response.claims

    assert_no_sources(case, result.id)


def test_document_filter_excludes_evidence(
    grounded_case,
    monkeypatch,
):
    case = grounded_case

    generate, _ = configure_provider(
        case,
        monkeypatch,
        [],
    )

    result = submit(
        case,
        request_for(
            case,
            document_ids=(case.empty_id,),
        ),
    )

    assert result.status == "insufficient_evidence"
    assert result.response.answer is None
    assert_no_sources(case, result.id)
    generate.assert_not_called()


def test_source_deleted_after_answer(
    grounded_case,
    monkeypatch,
):
    case = grounded_case

    generate, _ = configure_provider(
        case,
        monkeypatch,
        [SELECT, ACCEPT],
    )

    request = request_for(case)
    result = submit(case, request)

    assert result.status == "answered"

    delete_source(case)

    redacted = history(case, result.id)

    assert redacted.status == "redacted"
    assert redacted.response is None
    assert redacted.error_code == "SOURCE_DELETED"
    assert_no_sources(case, result.id)

    assert submit(case, request) == redacted
    assert generate.call_count == 2


def test_source_deleted_during_verification(
    grounded_case,
    monkeypatch,
):
    case = grounded_case
    calls = []

    def generate(self, request):
        calls.append(request)

        if len(calls) == 1:
            return SELECT

        if len(calls) == 2:
            delete_source(case)
            return ACCEPT

        raise AssertionError("Unexpected model call")

    provider_type = type(case.shared.provider)

    monkeypatch.setattr(
        provider_type,
        "generate",
        generate,
    )
    monkeypatch.setattr(
        provider_type,
        "count_input_tokens",
        lambda self, request: 100,
    )

    result = submit(case, request_for(case))

    assert len(calls) == 2
    assert result.status == "failed"
    assert result.error_code == "SOURCE_UNAVAILABLE"
    assert result.response is None
    assert_no_sources(case, result.id)


def test_provider_timeout_persisted(
    grounded_case,
    monkeypatch,
):
    case = grounded_case

    generate, _ = configure_provider(
        case,
        monkeypatch,
        [TimeoutError("private provider details")],
    )

    request = request_for(case)
    result = submit(case, request)

    assert result.status == "failed"
    assert result.error_code == "GENERATION_TIMEOUT"
    assert result.response is None

    assert_no_sources(case, result.id)
    assert submit(case, request) == result
    assert generate.call_count == 1
