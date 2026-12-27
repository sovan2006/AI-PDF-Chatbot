import asyncio

from fastapi import HTTPException, Request
from starlette.requests import ClientDisconnect

MAX_RETRIEVAL_BODY_BYTES = 64 * 1024
BODY_READ_TIMEOUT_SECONDS = 10


def declared_length(request: Request) -> int | None:
    values = request.headers.getlist("content-length")

    if not values:
        return None

    if len(values) != 1:
        raise HTTPException(
            status_code=400,
            detail="Invalid Content-Length.",
        )

    value = values[0].strip()

    if not value.isascii() or not value.isdecimal():
        raise HTTPException(
            status_code=400,
            detail="Invalid Content-Length.",
        )

    value = value.lstrip("0") or "0"

    if (
        len(value) > len(str(MAX_RETRIEVAL_BODY_BYTES))
        or int(value) > MAX_RETRIEVAL_BODY_BYTES
    ):
        raise HTTPException(
            status_code=413,
            detail="Retrieval request too large.",
        )

    return int(value)


async def bounded_request(request: Request) -> Request:
    encoding = request.headers.get("content-encoding", "identity")

    if encoding.lower() != "identity":
        raise HTTPException(
            status_code=415,
            detail="Compressed request bodies are not supported.",
        )

    expected = declared_length(request)

    body = bytearray()

    try:
        async with asyncio.timeout(BODY_READ_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_RETRIEVAL_BODY_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Retrieval request too large.",
                    )

                body.extend(chunk)

    except TimeoutError:
        raise HTTPException(
            status_code=408,
            detail="Request body timed out.",
        ) from None

    except ClientDisconnect:
        raise HTTPException(
            status_code=400,
            detail="Incomplete request body.",
        ) from None

    if expected is not None and len(body) != expected:
        raise HTTPException(
            status_code=400,
            detail="Incomplete request body.",
        )

    payload = bytes(body)
    delivered = False

    async def replay():
        nonlocal delivered

        if not delivered:
            delivered = True

            return {
                "type": "http.request",
                "body": payload,
                "more_body": False,
            }

        return await request.receive()

    return Request(
        request.scope,
        receive=replay,
    )
