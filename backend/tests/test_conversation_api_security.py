from uuid import uuid4

import pytest
from sqlalchemy import delete
from test_conversation_auth import auth_case as auth_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import make_response
from test_conversation_sources import source_case as source_case
from test_conversation_turn_api import (
    HEADERS,
    assert_safe,
    payload,
    submit,
)
from test_conversation_turn_api import api_case as api_case

from app.db.models import Document, WorkspaceMember
from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.services.conversation_auth import AuthenticatedConversationService

PRIVATE = "PRIVATE_CONVERSATION_DATA_12345"
PEER = {"Authorization": "Bearer peer"}
OUTSIDER = {"Authorization": "Bearer outsider"}


def conversation_url(case):
    return case.base.removesuffix("/turns")


def collection_url(case):
    return conversation_url(case).rsplit("/", 1)[0]


def test_crud_lifecycle(api_case):
    case = api_case
    url = conversation_url(case)

    read = case.client.get(url, headers=HEADERS)
    assert_safe(read, 200)

    renamed = case.client.patch(
        url,
        headers=HEADERS,
        json={"title": "Renamed conversation"},
    )

    assert_safe(renamed, 200)
    assert renamed.json()["title"] == "Renamed conversation"

    removed = case.client.delete(url, headers=HEADERS)
    assert_safe(removed, 204)
    assert removed.content == b""

    assert_safe(
        case.client.get(url, headers=HEADERS),
        404,
    )


def test_owner_listing_isolation(api_case):
    case = api_case
    url = collection_url(case)

    owner = case.client.get(url, headers=HEADERS)
    assert_safe(owner, 200)

    assert case.conversation_id in [item["id"] for item in owner.json()["items"]]

    peer = case.client.get(url, headers=PEER)
    assert_safe(peer, 200)
    assert peer.json()["items"] == []


def test_conversation_pagination(api_case):
    case = api_case
    url = collection_url(case)

    for index in range(2):
        response = case.client.post(
            url,
            headers=HEADERS,
            json={"title": f"Pagination test {index}"},
        )
        assert_safe(response, 201)

    first = case.client.get(
        url,
        headers=HEADERS,
        params={"limit": 2},
    )

    assert_safe(first, 200)
    data = first.json()

    assert len(data["items"]) == 2
    assert data["next_cursor"]

    second = case.client.get(
        url,
        headers=HEADERS,
        params={
            "limit": 2,
            "cursor": data["next_cursor"],
        },
    )

    assert_safe(second, 200)
    assert len(second.json()["items"]) == 1
    assert second.json()["next_cursor"] is None

    ids = [item["id"] for item in data["items"] + second.json()["items"]]

    assert len(set(ids)) == 3


@pytest.mark.parametrize(
    "method,suffix",
    [
        ("GET", ""),
        ("PATCH", ""),
        ("DELETE", ""),
        ("GET", "/turns"),
        ("GET", "/turns/unknown"),
    ],
)
def test_peer_cannot_access_private_conversation(
    api_case,
    method,
    suffix,
):
    case = api_case

    if suffix.endswith("/unknown"):
        suffix = f"/turns/{uuid4()}"

    kwargs = {}

    if method == "PATCH":
        kwargs["json"] = {"title": "Unauthorized change"}

    response = case.client.request(
        method,
        conversation_url(case) + suffix,
        headers=PEER,
        **kwargs,
    )

    assert_safe(response, 404)
    case.runtime.answer_authorized.assert_not_called()


def test_nonmember_denied(api_case):
    response = api_case.client.get(
        collection_url(api_case),
        headers=OUTSIDER,
    )

    assert_safe(response, 404)


def test_unknown_workspace(api_case):
    response = api_case.client.get(
        f"/api/v1/workspaces/{uuid4()}/conversations",
        headers=HEADERS,
    )

    assert_safe(response, 404)


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=101",
        "limit=abc",
        "limit=1&limit=2",
        "cursor=!",
        "cursor=",
        "unexpected=value",
    ],
)
def test_invalid_conversation_pagination(api_case, query):
    response = api_case.client.get(
        collection_url(api_case) + "?" + query,
        headers=HEADERS,
    )

    assert_safe(response, 422)


@pytest.mark.parametrize(
    "query",
    [
        "before_sequence=0",
        "before_sequence=9223372036854775808",
        "before_sequence=1&before_sequence=2",
        "unexpected=value",
    ],
)
def test_invalid_turn_pagination(api_case, query):
    response = api_case.client.get(
        api_case.base + "?" + query,
        headers=HEADERS,
    )

    assert_safe(response, 422)


@pytest.mark.parametrize(
    "body",
    [
        {"title": "x" * 151},
        {"title": "Invalid\nTitle"},
        {"title": "Valid", "owner_user_id": PRIVATE},
    ],
)
def test_invalid_creation_payload(api_case, body):
    response = api_case.client.post(
        collection_url(api_case),
        headers=HEADERS,
        json=body,
    )

    assert_safe(response, 422)
    assert PRIVATE not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {"query": PRIVATE},
        {"client_request_id": str(uuid4()), "query": ""},
        {
            "client_request_id": str(uuid4()),
            "query": "Valid question",
            "lease_token": PRIVATE,
        },
    ],
)
def test_invalid_turn_payload(api_case, body):
    response = submit(api_case, body)

    assert_safe(response, 422)
    assert PRIVATE not in response.text
    api_case.runtime.answer_authorized.assert_not_called()


def test_malformed_json(api_case):
    response = api_case.client.post(
        api_case.base,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
        content='{"query":"' + PRIVATE,
    )

    assert response.status_code in {400, 422}
    assert_safe(response, response.status_code)
    assert PRIVATE not in response.text


def test_oversized_request(api_case):
    response = submit(
        api_case,
        payload(query="x" * 2_000_000),
    )

    assert_safe(response, 413)
    api_case.runtime.answer_authorized.assert_not_called()


def test_invalid_uuid_is_sanitized(api_case):
    response = api_case.client.get(
        collection_url(api_case) + "/" + PRIVATE,
        headers=HEADERS,
    )

    assert_safe(response, 422)
    assert PRIVATE not in response.text


@pytest.mark.parametrize(
    "error,status",
    [
        (InvalidAccessToken, 401),
        (InsufficientScope, 403),
        (IdentityProviderUnavailable, 503),
    ],
)
def test_authentication_errors(api_case, error, status):
    verifier = api_case.application.state.auth_verifier
    verifier.verify.side_effect = error()

    response = api_case.client.get(
        conversation_url(api_case),
        headers=HEADERS,
    )

    assert_safe(response, status)
    api_case.runtime.answer_authorized.assert_not_called()


def test_unexpected_error_is_sanitized(
    api_case,
    monkeypatch,
):
    def fail(*args, **kwargs):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(
        AuthenticatedConversationService,
        "get",
        fail,
    )

    response = api_case.client.get(
        conversation_url(api_case),
        headers=HEADERS,
    )

    assert_safe(response, 500)
    assert PRIVATE not in response.text


def test_membership_revocation(api_case):
    case = api_case
    auth = case.auth

    first = submit(case, payload())
    assert_safe(first, 200)

    with auth.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == auth.workspace_id,
                WorkspaceMember.user_id == auth.owner_id,
            )
        )

    response = case.client.get(
        conversation_url(case),
        headers=HEADERS,
    )

    assert_safe(response, 404)
    assert_safe(submit(case, payload()), 404)

    assert case.runtime.answer_authorized.call_count == 1


def test_turn_history_pagination(api_case):
    case = api_case

    for index in range(3):
        result = submit(
            case,
            payload(query=f"Question number {index + 1}"),
        )
        assert_safe(result, 200)

    first = case.client.get(
        case.base,
        headers=HEADERS,
        params={"limit": 2},
    )

    assert_safe(first, 200)
    page = first.json()

    assert [item["sequence_number"] for item in page["items"]] == [3, 2]

    assert page["next_before_sequence"] == 2

    second = case.client.get(
        case.base,
        headers=HEADERS,
        params={
            "limit": 2,
            "before_sequence": page["next_before_sequence"],
        },
    )

    assert_safe(second, 200)
    assert second.json()["items"][0]["sequence_number"] == 1
    assert second.json()["next_before_sequence"] is None


def test_redacted_answer_not_exposed(api_case, source_case):
    case = api_case

    case.runtime.answer_authorized.return_value = make_response(source_case)

    response = submit(
        case,
        payload(document_ids=[str(source_case.document_id)]),
    )

    assert_safe(response, 200)
    assert response.json()["status"] == "answered"

    turn = response.json()

    with case.auth.factory.begin() as session:
        session.execute(delete(Document).where(Document.id == source_case.document_id))

    read = case.client.get(
        f"{case.base}/{turn['id']}",
        headers=HEADERS,
    )

    assert_safe(read, 200)
    assert read.json()["status"] == "redacted"
    assert read.json()["response"] is None
    assert read.json()["error_code"] == "SOURCE_DELETED"


def test_complete_openapi_contract(api_case):
    base = "/api/v1/workspaces/{workspace_id}/conversations"
    conversation = base + "/{conversation_id}"

    paths = api_case.application.openapi()["paths"]

    expected = {
        base: {"get", "post"},
        conversation: {"get", "patch", "delete"},
        conversation + "/turns": {"get", "post"},
        conversation + "/turns/{turn_id}": {"get"},
    }

    for path, methods in expected.items():
        for method in methods:
            assert paths[path][method]["security"]

    assert "202" in paths[conversation + "/turns"]["post"]["responses"]
