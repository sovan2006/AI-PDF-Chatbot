from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_conversation_auth import auth_case as auth_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_api import (
    HEADERS,
    assert_safe,
    payload,
    submit,
)
from test_conversation_turn_api import api_case as api_case

from app.schemas.generation import GenerationResponse

ORIGIN = "http://localhost:5173"


def generation_url(case):
    collection = case.base.removesuffix("/turns").rsplit("/", 1)[0]

    return collection.removesuffix("/conversations") + "/generation/answer"


def install_blocking_runtime(case):
    entered = Event()
    release = Event()

    def answer(*args):
        entered.set()

        if not release.wait(timeout=20):
            raise TimeoutError("Test runtime deadline exceeded")

        return GenerationResponse(
            status="insufficient_evidence",
            claims=(),
            citations=(),
        )

    case.runtime.answer_authorized.side_effect = answer

    return entered, release


def test_concurrent_http_replay_and_shared_capacity(api_case):
    case = api_case
    entered, release = install_blocking_runtime(case)

    body = payload()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(submit, case, body)

        try:
            assert entered.wait(timeout=10)

            replay = submit(
                case,
                body,
                headers={
                    **HEADERS,
                    "Origin": ORIGIN,
                },
            )

            assert_safe(replay, 202)
            assert replay.json()["status"] == "processing"
            assert replay.headers["Retry-After"] == "1"

            assert replay.headers["Access-Control-Allow-Origin"] == ORIGIN

            assert (
                "retry-after" in replay.headers["Access-Control-Expose-Headers"].lower()
            )

            changed = submit(
                case,
                {
                    **body,
                    "query": "Changed question",
                },
            )

            assert_safe(changed, 409)

            competing = submit(case, payload())
            assert_safe(competing, 409)

            standalone = case.client.post(
                generation_url(case),
                headers=HEADERS,
                json={"query": "Another question"},
            )

            assert_safe(standalone, 503)
            assert standalone.headers["Retry-After"] == "1"

            assert case.runtime.answer_authorized.call_count == 1

        finally:
            release.set()

        result = future.result(timeout=10)

    assert_safe(result, 200)
    assert result.json()["status"] == "insufficient_evidence"

    completed = submit(case, body)
    assert_safe(completed, 200)

    assert completed.json() == result.json()
    assert case.runtime.answer_authorized.call_count == 1


def test_standalone_generation_blocks_conversation_inference(
    api_case,
):
    case = api_case
    entered, release = install_blocking_runtime(case)

    def generate():
        return case.client.post(
            generation_url(case),
            headers=HEADERS,
            json={"query": "Standalone generation"},
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(generate)

        try:
            assert entered.wait(timeout=10)

            request = payload()
            blocked = submit(case, request)

            assert_safe(blocked, 200)
            assert blocked.json()["status"] == "failed"

            assert blocked.json()["error_code"] == ("GENERATION_UNAVAILABLE")

            assert case.runtime.answer_authorized.call_count == 1

        finally:
            release.set()

        standalone = future.result(timeout=10)

    assert_safe(standalone, 200)

    replay = submit(case, request)
    assert_safe(replay, 200)
    assert replay.json() == blocked.json()

    retry = submit(case, payload())

    assert_safe(retry, 200)
    assert retry.json()["status"] == "insufficient_evidence"
    assert case.runtime.answer_authorized.call_count == 2
