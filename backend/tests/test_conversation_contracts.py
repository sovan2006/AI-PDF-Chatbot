from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationListResponse,
    ConversationRename,
    ConversationSummary,
    ConversationTurnListQuery,
    ConversationTurnRequest,
)
from app.schemas.generation import GenerationRequest


def test_default_title():
    request = ConversationCreate()

    assert request.title == "New conversation"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("  Machine learning  ", "Machine learning"),
        ("বাংলা গবেষণা", "বাংলা গবেষণা"),
        ("हिंदी दस्तावेज़", "हिंदी दस्तावेज़"),
        ("Cafe\u0301", "Café"),
        ("A" * 150, "A" * 150),
    ],
)
def test_valid_title(title, expected):
    assert ConversationCreate(title=title).title == expected
    assert ConversationRename(title=title).title == expected


@pytest.mark.parametrize(
    "model",
    [ConversationCreate, ConversationRename],
)
@pytest.mark.parametrize(
    "title",
    [
        "",
        "   ",
        "A" * 151,
        "Invalid\nTitle",
        "Invalid\tTitle",
        "Invalid\x00Title",
        "Invalid\u2028Title",
        "\ud800",
        123,
        None,
    ],
)
def test_invalid_title(model, title):
    with pytest.raises(ValidationError):
        model(title=title)


def test_rename_requires_title():
    with pytest.raises(ValidationError):
        ConversationRename()


@pytest.mark.parametrize(
    "field",
    ["workspace_id", "owner_user_id", "id"],
)
def test_client_cannot_override_identity(field):
    with pytest.raises(ValidationError):
        ConversationCreate(**{field: str(uuid4())})


def test_request_is_immutable():
    request = ConversationCreate()

    with pytest.raises(ValidationError):
        request.title = "Changed"


def test_turn_request_reuses_generation_validation():
    document_id = uuid4()
    request_id = uuid4()

    request = ConversationTurnRequest(
        client_request_id=request_id,
        query="  Explain   vector search  ",
        document_ids=[document_id],
        top_k=5,
        answer_language="en",
    )

    assert request.client_request_id == request_id
    assert request.query == "Explain vector search"
    assert request.document_ids == (document_id,)

    generation = request.to_generation_request()

    assert type(generation) is GenerationRequest

    assert generation.model_dump() == request.model_dump(exclude={"client_request_id"})


def test_turn_requires_request_id():
    with pytest.raises(ValidationError):
        ConversationTurnRequest(query="Explain retrieval")


@pytest.mark.parametrize(
    "overrides",
    [
        {"client_request_id": "invalid"},
        {"client_request_id": "00000000-0000-0000-0000-000000000000"},
        {"client_request_id": "123e4567-e89b-12d3-a456-426614174000"},
        {"query": ""},
        {"query": "   "},
        {"query": "\x00"},
        {"query": "A" * 4001},
        {"top_k": True},
        {"top_k": 0},
        {"top_k": 21},
        {"document_ids": []},
        {"document_ids": [None]},
        {"answer_language": "fr"},
        {"workspace_id": str(uuid4())},
        {"history": ["untrusted client context"]},
        {"response_payload": {}},
        {"status": "answered"},
    ],
)
def test_invalid_turn_request(overrides):
    values = {
        "client_request_id": uuid4(),
        "query": "Explain retrieval",
    }

    values.update(overrides)

    with pytest.raises(ValidationError):
        ConversationTurnRequest(**values)


def test_duplicate_document_ids_rejected():
    document_id = uuid4()

    with pytest.raises(
        ValidationError,
        match="DUPLICATE_DOCUMENT_IDS",
    ):
        ConversationTurnRequest(
            client_request_id=uuid4(),
            query="Explain document",
            document_ids=[document_id, document_id],
        )


def test_default_pagination():
    assert ConversationListQuery().limit == 20
    assert ConversationTurnListQuery().limit == 20

    assert ConversationListQuery().cursor is None

    assert ConversationTurnListQuery().before_sequence is None


@pytest.mark.parametrize("limit", [0, 101, True, "20", 1.5])
def test_invalid_page_limit(limit):
    with pytest.raises(ValidationError):
        ConversationListQuery(limit=limit)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "A" * 513,
        "invalid cursor",
        "../../private",
    ],
)
def test_invalid_cursor(cursor):
    with pytest.raises(ValidationError):
        ConversationListQuery(cursor=cursor)


def test_valid_cursor():
    query = ConversationListQuery(
        limit=100,
        cursor="abc_DEF-123",
    )

    assert query.limit == 100
    assert query.cursor == "abc_DEF-123"


@pytest.mark.parametrize(
    "sequence",
    [0, -1, True, "1", 2**63],
)
def test_invalid_sequence_cursor(sequence):
    with pytest.raises(ValidationError):
        ConversationTurnListQuery(before_sequence=sequence)


def test_valid_sequence_cursor():
    query = ConversationTurnListQuery(
        before_sequence=2**63 - 1,
    )

    assert query.before_sequence == 2**63 - 1


def summary_data():
    now = datetime.now(UTC)

    return {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "title": "Research notes",
        "created_at": now,
        "updated_at": now,
    }


def test_summary_ignores_private_orm_attributes():
    row = SimpleNamespace(
        **summary_data(),
        owner_user_id=uuid4(),
        lease_token=uuid4(),
    )

    summary = ConversationSummary.model_validate(row)

    exported = summary.model_dump()

    assert "owner_user_id" not in exported
    assert "lease_token" not in exported


def test_invalid_timestamp_order():
    values = summary_data()

    values["updated_at"] = values["created_at"] - timedelta(seconds=1)

    with pytest.raises(ValidationError):
        ConversationSummary(**values)


def test_naive_timestamp_rejected():
    values = summary_data()

    values["created_at"] = values["created_at"].replace(tzinfo=None)

    with pytest.raises(ValidationError):
        ConversationSummary(**values)


def test_conversation_list_response():
    summary = ConversationSummary(**summary_data())

    response = ConversationListResponse(
        items=[summary],
        next_cursor="next_page-123",
    )

    assert response.items == (summary,)
    assert response.next_cursor == "next_page-123"


def test_empty_conversation_list():
    response = ConversationListResponse(items=[])

    assert response.items == ()
    assert response.next_cursor is None


def test_oversized_conversation_list_rejected():
    summary = ConversationSummary(**summary_data())

    with pytest.raises(ValidationError):
        ConversationListResponse(items=[summary] * 101)


def test_title_expansion_after_normalization():
    title = "\u0344" * 76

    with pytest.raises(
        ValidationError,
        match="CONVERSATION_TITLE_TOO_LONG",
    ):
        ConversationCreate(title=title)
