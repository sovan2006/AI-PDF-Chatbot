import base64
import struct
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.conversation_cursor import (
    decode_conversation_cursor,
    encode_conversation_cursor,
)


@pytest.fixture
def cursor_case():
    return (
        datetime.now(UTC),
        uuid4(),
        uuid4(),
        uuid4(),
    )


def test_cursor_roundtrip(cursor_case):
    timestamp, identifier, workspace, user = cursor_case

    cursor = encode_conversation_cursor(*cursor_case)

    assert decode_conversation_cursor(cursor, workspace, user) == (
        timestamp,
        identifier,
    )


def test_cursor_timezone_normalization(cursor_case):
    timestamp, identifier, workspace, user = cursor_case

    local_time = timestamp.astimezone(timezone(timedelta(hours=5, minutes=30)))

    cursor = encode_conversation_cursor(
        local_time,
        identifier,
        workspace,
        user,
    )

    decoded, _ = decode_conversation_cursor(cursor, workspace, user)

    assert decoded == timestamp
    assert decoded.tzinfo == UTC


def test_naive_datetime_rejected(cursor_case):
    timestamp, identifier, workspace, user = cursor_case

    with pytest.raises(
        ValueError,
        match="INVALID_CURSOR_TIMESTAMP",
    ):
        encode_conversation_cursor(
            timestamp.replace(tzinfo=None),
            identifier,
            workspace,
            user,
        )


@pytest.mark.parametrize(
    "cursor",
    ["", "bad", "!!!!", "AAAA", "a" * 512],
)
def test_malformed_cursor(cursor_case, cursor):
    _, _, workspace, user = cursor_case

    with pytest.raises(HTTPException) as exc:
        decode_conversation_cursor(cursor, workspace, user)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Invalid conversation cursor."


@pytest.mark.parametrize(
    "scope",
    ["workspace", "user"],
)
def test_cursor_scope_mismatch(cursor_case, scope):
    _, _, workspace, user = cursor_case

    cursor = encode_conversation_cursor(*cursor_case)

    if scope == "workspace":
        workspace = uuid4()
    else:
        user = uuid4()

    with pytest.raises(HTTPException) as exc:
        decode_conversation_cursor(cursor, workspace, user)

    assert exc.value.status_code == 400


def test_invalid_cursor_version(cursor_case):
    _, _, workspace, user = cursor_case

    cursor = encode_conversation_cursor(*cursor_case)
    payload = bytearray(base64.urlsafe_b64decode(cursor))

    payload[0] = 2

    invalid = base64.urlsafe_b64encode(payload).decode("ascii")

    with pytest.raises(HTTPException) as exc:
        decode_conversation_cursor(invalid, workspace, user)

    assert exc.value.status_code == 400


def test_cursor_timestamp_overflow(cursor_case):
    _, _, workspace, user = cursor_case

    cursor = encode_conversation_cursor(*cursor_case)

    payload = bytearray(base64.urlsafe_b64decode(cursor))

    struct.pack_into(">q", payload, 1, 2**63 - 1)

    invalid = base64.urlsafe_b64encode(payload).decode("ascii")

    with pytest.raises(HTTPException) as exc:
        decode_conversation_cursor(invalid, workspace, user)

    assert exc.value.status_code == 400


def test_cursor_padding_rejected(cursor_case):
    _, _, workspace, user = cursor_case

    cursor = encode_conversation_cursor(*cursor_case)

    with pytest.raises(HTTPException) as exc:
        decode_conversation_cursor(
            cursor + "=",
            workspace,
            user,
        )

    assert exc.value.status_code == 400
