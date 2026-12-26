from uuid import uuid4

import pytest

from app.schemas.conversation import ConversationTurnRequest
from app.services.conversation_fingerprint import (
    build_request_fingerprint,
)


def make_request(**overrides):
    values = {
        "client_request_id": uuid4(),
        "query": "Explain document retrieval",
    }

    values.update(overrides)

    return ConversationTurnRequest(**values)


def test_fingerprint_format():
    fingerprint = build_request_fingerprint(make_request())

    assert len(fingerprint) == 64
    assert fingerprint == fingerprint.lower()

    int(fingerprint, 16)


def test_request_id_not_part_of_fingerprint():
    assert build_request_fingerprint(make_request()) == build_request_fingerprint(
        make_request()
    )


def test_normalized_query_fingerprint():
    first = make_request(query=" Explain   document retrieval ")

    second = make_request(query="Explain document retrieval")

    assert build_request_fingerprint(first) == build_request_fingerprint(second)


def test_document_filter_order_independent():
    documents = [uuid4(), uuid4()]

    first = make_request(document_ids=documents)

    second = make_request(document_ids=list(reversed(documents)))

    assert build_request_fingerprint(first) == build_request_fingerprint(second)


@pytest.mark.parametrize(
    "overrides",
    [
        {"query": "Different question"},
        {"answer_language": "bn"},
        {"top_k": 5},
        {"document_ids": [uuid4()]},
    ],
)
def test_changed_request_changes_fingerprint(overrides):
    first = make_request()
    second = make_request(**overrides)

    assert build_request_fingerprint(first) != build_request_fingerprint(second)


def test_multilingual_unicode_normalization():
    first = make_request(query="বাংলা Cafe\u0301")

    second = make_request(query="বাংলা Café")

    assert build_request_fingerprint(first) == build_request_fingerprint(second)
