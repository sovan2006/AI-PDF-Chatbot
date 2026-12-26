import base64
import hashlib
import struct
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException

_CURSOR_VERSION = 1
_CURSOR_FORMAT = struct.Struct(">Bq16s32s")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _scope_digest(
    workspace_id: UUID,
    user_id: UUID,
) -> bytes:
    return hashlib.sha256(
        b"documind-conversation-list-v1\x00" + workspace_id.bytes + user_id.bytes
    ).digest()


def encode_conversation_cursor(
    updated_at: datetime,
    conversation_id: UUID,
    workspace_id: UUID,
    user_id: UUID,
) -> str:
    if updated_at.tzinfo is None or updated_at.utcoffset() is None:
        raise ValueError("INVALID_CURSOR_TIMESTAMP")

    delta = updated_at.astimezone(UTC) - _EPOCH

    microseconds = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds

    payload = _CURSOR_FORMAT.pack(
        _CURSOR_VERSION,
        microseconds,
        conversation_id.bytes,
        _scope_digest(workspace_id, user_id),
    )

    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_conversation_cursor(
    cursor: str,
    workspace_id: UUID,
    user_id: UUID,
) -> tuple[datetime, UUID]:
    try:
        payload = base64.b64decode(
            cursor,
            altchars=b"-_",
            validate=True,
        )

        version, microseconds, identifier, scope = _CURSOR_FORMAT.unpack(payload)

        if (
            version != _CURSOR_VERSION
            or scope != _scope_digest(workspace_id, user_id)
            or base64.urlsafe_b64encode(payload).decode("ascii") != cursor
        ):
            raise ValueError("INVALID_CURSOR")

        updated_at = _EPOCH + timedelta(microseconds=microseconds)

        return updated_at, UUID(bytes=identifier)

    except (ValueError, OverflowError, struct.error):
        raise HTTPException(
            status_code=400,
            detail="Invalid conversation cursor.",
        ) from None
