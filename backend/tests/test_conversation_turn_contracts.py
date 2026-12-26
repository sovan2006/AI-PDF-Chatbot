from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.conversation_turn import (
    ConversationTurnListResponse,
    ConversationTurnResponse,
)
from app.schemas.generation import GenerationResponse


def answered_response():
    quote = "PostgreSQL stores data."

    return GenerationResponse(
        status="answered",
        claims=[
            {
                "text": quote,
                "evidence": [
                    {
                        "citation_id": "S1",
                        "quote": quote,
                    }
                ],
            }
        ],
        citations=[
            {
                "citation_id": "S1",
                "document_id": uuid4(),
                "original_filename": "database.pdf",
                "page_number": 1,
                "chunk_index": 1,
                "start_char": 0,
                "end_char": len(quote),
                "text_source": "native",
                "normalization_status": "usable",
            }
        ],
    )


def abstained_response():
    return GenerationResponse(
        status="insufficient_evidence",
        claims=[],
        citations=[],
    )


def turn_values(status="processing", **overrides):
    now = datetime.now(UTC)

    values = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "conversation_id": uuid4(),
        "client_request_id": uuid4(),
        "sequence_number": 1,
        "question": "Explain PostgreSQL",
        "answer_language": "en",
        "status": status,
        "created_at": now,
        "completed_at": None,
        "response": None,
        "error_code": None,
    }

    if status != "processing":
        values["completed_at"] = now

    if status == "answered":
        values["response"] = answered_response()

    elif status == "insufficient_evidence":
        values["response"] = abstained_response()

    elif status == "failed":
        values["error_code"] = "GENERATION_FAILED"

    elif status == "redacted":
        values["error_code"] = "SOURCE_DELETED"

    values.update(overrides)

    return values


def make_turn(status="processing", **overrides):
    return ConversationTurnResponse(**turn_values(status, **overrides))


@pytest.mark.parametrize(
    "status",
    [
        "processing",
        "answered",
        "insufficient_evidence",
        "failed",
        "redacted",
    ],
)
def test_valid_turn_states(status):
    turn = make_turn(status)

    assert turn.status == status


def test_answer_and_citations():
    turn = make_turn("answered")

    assert turn.response.answer == "PostgreSQL stores data. [S1]"

    assert len(turn.response.citations) == 1


def test_abstention_has_no_answer():
    turn = make_turn("insufficient_evidence")

    assert turn.response.answer is None
    assert turn.response.claims == ()
    assert turn.response.citations == ()


@pytest.mark.parametrize(
    ("status", "overrides"),
    [
        (
            "processing",
            {"response": answered_response()},
        ),
        (
            "processing",
            {"error_code": "GENERATION_FAILED"},
        ),
        (
            "processing",
            {"completed_at": datetime.now(UTC)},
        ),
        ("answered", {"response": None}),
        (
            "answered",
            {"response": abstained_response()},
        ),
        (
            "answered",
            {"error_code": "GENERATION_FAILED"},
        ),
        (
            "insufficient_evidence",
            {"response": answered_response()},
        ),
        (
            "failed",
            {"response": answered_response()},
        ),
        ("failed", {"error_code": None}),
        (
            "failed",
            {"error_code": "SOURCE_DELETED"},
        ),
        (
            "redacted",
            {"response": answered_response()},
        ),
        ("redacted", {"error_code": None}),
        (
            "redacted",
            {"error_code": "GENERATION_FAILED"},
        ),
        ("answered", {"completed_at": None}),
    ],
)
def test_invalid_state_combinations(status, overrides):
    with pytest.raises(ValidationError):
        make_turn(status, **overrides)


def test_invalid_completion_timestamp():
    now = datetime.now(UTC)

    with pytest.raises(
        ValidationError,
        match="INVALID_TURN_TIMESTAMPS",
    ):
        make_turn(
            "answered",
            created_at=now,
            completed_at=now - timedelta(seconds=1),
        )


@pytest.mark.parametrize(
    "question",
    [
        " Explain PostgreSQL",
        "Explain   PostgreSQL",
        "Explain\nPostgreSQL",
    ],
)
def test_non_canonical_question(question):
    with pytest.raises(
        ValidationError,
        match="NON_CANONICAL_STORED_QUESTION",
    ):
        make_turn(question=question)


@pytest.mark.parametrize(
    "error_code",
    [
        "GENERATION_FAILED",
        "GENERATION_UNAVAILABLE",
        "GENERATION_TIMEOUT",
        "TURN_LEASE_EXPIRED",
        "SOURCE_UNAVAILABLE",
    ],
)
def test_valid_failure_codes(error_code):
    turn = make_turn(
        "failed",
        error_code=error_code,
    )

    assert turn.error_code == error_code


def test_redacted_unavailable_source():
    turn = make_turn(
        "redacted",
        error_code="SOURCE_UNAVAILABLE",
    )

    assert turn.response is None


def test_unknown_error_code_rejected():
    with pytest.raises(ValidationError):
        make_turn(
            "failed",
            error_code="PRIVATE_DATABASE_ERROR",
        )


@pytest.mark.parametrize(
    "field",
    [
        "lease_token",
        "lease_expires_at",
        "request_fingerprint",
        "response_payload",
    ],
)
def test_private_fields_not_exposed(field):
    with pytest.raises(ValidationError):
        make_turn(**{field: "private-value"})

    assert field not in make_turn().model_dump()


def test_empty_page():
    page = ConversationTurnListResponse(items=[])

    assert page.items == ()
    assert page.next_before_sequence is None


def test_empty_page_cannot_have_cursor():
    with pytest.raises(
        ValidationError,
        match="EMPTY_PAGE_HAS_CURSOR",
    ):
        ConversationTurnListResponse(
            items=[],
            next_before_sequence=1,
        )


def two_turns():
    first = make_turn(sequence_number=3)

    second = make_turn(
        sequence_number=2,
        workspace_id=first.workspace_id,
        conversation_id=first.conversation_id,
    )

    return first, second


def test_descending_turn_page():
    first, second = two_turns()

    page = ConversationTurnListResponse(
        items=[first, second],
        next_before_sequence=2,
    )

    assert page.items == (first, second)


@pytest.mark.parametrize(
    "field",
    ["workspace_id", "conversation_id"],
)
def test_mixed_conversation_page_rejected(field):
    first, second = two_turns()

    values = second.model_dump()
    values[field] = uuid4()

    modified = ConversationTurnResponse(**values)

    with pytest.raises(
        ValidationError,
        match="MIXED_CONVERSATION_PAGE",
    ):
        ConversationTurnListResponse(items=[first, modified])


def test_ascending_page_rejected():
    first, second = two_turns()

    with pytest.raises(
        ValidationError,
        match="INVALID_TURN_PAGE_ORDER",
    ):
        ConversationTurnListResponse(items=[second, first])


def test_duplicate_sequence_rejected():
    first, _ = two_turns()

    with pytest.raises(
        ValidationError,
        match="INVALID_TURN_PAGE_ORDER",
    ):
        ConversationTurnListResponse(items=[first, first])


def test_mismatched_page_cursor():
    first, second = two_turns()

    with pytest.raises(
        ValidationError,
        match="INVALID_TURN_PAGE_CURSOR",
    ):
        ConversationTurnListResponse(
            items=[first, second],
            next_before_sequence=3,
        )


def test_persisted_generation_response_roundtrip():
    response = answered_response()

    payload = response.model_dump(
        mode="json",
        exclude={"answer"},
    )

    assert "answer" not in payload

    restored = GenerationResponse.model_validate(payload)

    assert restored == response
