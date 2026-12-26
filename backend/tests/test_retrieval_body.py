import asyncio

import pytest
from fastapi import HTTPException, Request
from test_retrieval_api import (
    HEADERS,
    PRIVATE,
    URL,
    assert_safe_response,
)
from test_retrieval_api import client as client
from test_retrieval_api import empty_result as empty_result
from test_retrieval_api import service as service
from test_retrieval_api import verifier as verifier

from app.api.v1 import retrieval_body
from app.api.v1.retrieval_body import (
    MAX_RETRIEVAL_BODY_BYTES,
    bounded_request,
)

LIMIT = MAX_RETRIEVAL_BODY_BYTES


def make_request(messages, headers=()):
    events = iter(messages)

    async def receive():
        return next(events)

    return Request(
        {
            "type": "http",
            "method": "POST",
            "headers": list(headers),
        },
        receive=receive,
    )


def event(body=b"", more=False):
    return {
        "type": "http.request",
        "body": body,
        "more_body": more,
    }


def check_rejected(messages, status, headers=()):
    request = make_request(messages, headers)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(bounded_request(request))

    assert exc.value.status_code == status


def test_streamed_body_over_limit():
    check_rejected(
        [
            event(b"x" * (LIMIT // 2), True),
            event(b"x" * (LIMIT // 2), True),
            event(b"x"),
        ],
        413,
    )


@pytest.mark.parametrize(
    "length",
    [
        str(LIMIT + 1).encode(),
        b"9999999999999999999999999999999",
    ],
)
def test_declared_oversized_body(length):
    check_rejected(
        [],
        413,
        [(b"content-length", length)],
    )


@pytest.mark.parametrize(
    "length",
    [b"", b"-1", b"1.5", b"invalid", b"10,20"],
)
def test_invalid_content_length(length):
    check_rejected(
        [],
        400,
        [(b"content-length", length)],
    )


def test_duplicate_content_length():
    check_rejected(
        [],
        400,
        [
            (b"content-length", b"10"),
            (b"content-length", b"20"),
        ],
    )


def test_mismatched_content_length():
    check_rejected(
        [event(b"abc")],
        400,
        [(b"content-length", b"4")],
    )


def test_client_disconnect():
    check_rejected(
        [
            event(b"abc", True),
            {"type": "http.disconnect"},
        ],
        400,
    )


def test_valid_stream_replay():
    async def run():
        request = make_request(
            [
                event(b"abc", True),
                event(b"def"),
                {"type": "http.disconnect"},
            ],
            [(b"content-length", b"0006")],
        )

        bounded = await bounded_request(request)

        assert await bounded.body() == b"abcdef"

        assert await bounded.receive() == {"type": "http.disconnect"}

    asyncio.run(run())


def test_body_read_timeout(monkeypatch):
    monkeypatch.setattr(
        retrieval_body,
        "BODY_READ_TIMEOUT_SECONDS",
        0.01,
    )

    async def receive():
        await asyncio.sleep(1)

    request = Request(
        {
            "type": "http",
            "headers": [],
        },
        receive=receive,
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(bounded_request(request))

    assert exc.value.status_code == 408


def test_api_rejects_oversized_body(
    client,
    service,
    verifier,
):
    response = client.post(
        URL,
        content=PRIVATE.encode() + b"x" * LIMIT,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
    )

    assert_safe_response(response, 413)

    service.search_authorized_with_context.assert_not_called()
    verifier.verify.assert_not_called()


def test_exact_body_limit(client, service):
    payload = b'{"query":"machine"}'

    payload += b" " * (LIMIT - len(payload))

    assert len(payload) == LIMIT

    response = client.post(
        URL,
        content=payload,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
    )

    assert_safe_response(response, 200)

    service.search_authorized_with_context.assert_called_once()


def test_oversized_request_without_authentication(client, service):
    response = client.post(
        URL,
        content=b"x" * (LIMIT + 1),
        headers={"Content-Type": "application/json"},
    )

    assert_safe_response(response, 413)

    service.search_authorized_with_context.assert_not_called()


def test_body_limit_openapi(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = "/api/v1/workspaces/{workspace_id}/retrieval/search"

    operation = response.json()["paths"][path]["post"]

    assert {"400", "408", "413"}.issubset(operation["responses"])
