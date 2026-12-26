import asyncio
import json
from typing import cast

import httpx

from app.generation.provider import ProviderRequest

MAX_HTTP_RESPONSE_BYTES = 1048576
DEFAULT_LLAMA_PORT = 8089
DEFAULT_CONTEXT_WINDOW = 4096


class LlamaCppError(RuntimeError):
    pass


class LlamaCppProvider:
    def __init__(
        self,
        *,
        port: int = DEFAULT_LLAMA_PORT,
        context_window_tokens: int = DEFAULT_CONTEXT_WINDOW,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("INVALID_LLAMA_PORT")

        if (
            type(context_window_tokens) is not int
            or not 256 <= context_window_tokens <= 32768
        ):
            raise ValueError("INVALID_LLAMA_CONTEXT_WINDOW")

        self._base_url = f"http://127.0.0.1:{port}"
        self._transport = transport

        self.context_window_tokens = context_window_tokens

    async def _post(
        self,
        client: httpx.AsyncClient,
        path: str,
        payload: dict,
    ) -> dict:
        async with client.stream(
            "POST",
            path,
            json=payload,
        ) as response:
            if response.status_code != 200:
                raise LlamaCppError("LLAMA_HTTP_FAILURE")

            if (
                response.headers.get(
                    "content-encoding",
                    "identity",
                ).lower()
                != "identity"
            ):
                raise LlamaCppError("INVALID_LLAMA_CONTENT_ENCODING")

            declared = response.headers.get("content-length")

            if declared is not None:
                if (
                    not declared.isascii()
                    or not declared.isdecimal()
                    or len(declared) > 10
                ):
                    raise LlamaCppError("INVALID_LLAMA_CONTENT_LENGTH")

                if int(declared) > MAX_HTTP_RESPONSE_BYTES:
                    raise LlamaCppError("LLAMA_RESPONSE_TOO_LARGE")

            body = bytearray()

            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > MAX_HTTP_RESPONSE_BYTES:
                    raise LlamaCppError("LLAMA_RESPONSE_TOO_LARGE")

                body.extend(chunk)

        try:
            result = json.loads(body.decode("utf-8"))

        except (ValueError, RecursionError):
            raise LlamaCppError("INVALID_LLAMA_JSON_RESPONSE") from None

        if not isinstance(result, dict):
            raise LlamaCppError("INVALID_LLAMA_JSON_RESPONSE")

        return result

    async def _prepare_tokens(
        self,
        client: httpx.AsyncClient,
        request: ProviderRequest,
    ) -> list[int]:
        try:
            user_data = json.loads(request.prompt.user)

        except (ValueError, RecursionError):
            raise LlamaCppError("INVALID_LLAMA_PROMPT") from None

        if not isinstance(user_data, dict):
            raise LlamaCppError("INVALID_LLAMA_PROMPT")

        # Prevent raw ChatML markers in untrusted Qwen content.
        # JSON decoding still restores the original evidence.
        safe_user = request.prompt.user.replace("<", r"\u003c").replace(">", r"\u003e")

        schema = json.dumps(
            request.output_schema,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        system = request.prompt.system + "\nOutput JSON schema:\n" + schema

        formatted = await self._post(
            client,
            "/apply-template",
            {
                "messages": [
                    {
                        "role": "system",
                        "content": system,
                    },
                    {
                        "role": "user",
                        "content": safe_user,
                    },
                ]
            },
        )

        prompt = formatted.get("prompt")

        if not isinstance(prompt, str) or not prompt.strip():
            raise LlamaCppError("INVALID_LLAMA_TEMPLATE")

        result = await self._post(
            client,
            "/tokenize",
            {
                "content": prompt,
                "add_special": False,
                "parse_special": True,
                "with_pieces": False,
            },
        )

        tokens = result.get("tokens")

        if (
            not isinstance(tokens, list)
            or not tokens
            or any(type(token) is not int or token < 0 for token in tokens)
        ):
            raise LlamaCppError("INVALID_LLAMA_TOKENS")

        return tokens

    async def _generate(
        self,
        client: httpx.AsyncClient,
        request: ProviderRequest,
        tokens: list[int],
    ) -> str:
        if len(tokens) + request.max_output_tokens > self.context_window_tokens:
            raise LlamaCppError("LLAMA_CONTEXT_OVERFLOW")

        result = await self._post(
            client,
            "/completion",
            {
                "prompt": tokens,
                "stream": False,
                "n_predict": request.max_output_tokens,
                "n_cmpl": 1,
                "temperature": 0.0,
                "cache_prompt": False,
                "return_tokens": True,
                "json_schema": request.output_schema,
                "response_fields": [
                    "content",
                    "tokens",
                    "tokens_evaluated",
                    "stop_type",
                    "truncated",
                ],
            },
        )

        if result.get("truncated") is not False or result.get("stop_type") not in (
            "eos",
            "word",
        ):
            raise LlamaCppError("LLAMA_INCOMPLETE_GENERATION")

        evaluated = result.get("tokens_evaluated")

        if type(evaluated) is not int or evaluated != len(tokens):
            raise LlamaCppError("LLAMA_INPUT_TOKEN_MISMATCH")

        generated = result.get("tokens")

        if (
            not isinstance(generated, list)
            or not generated
            or len(generated) > request.max_output_tokens
            or any(type(token) is not int or token < 0 for token in generated)
        ):
            raise LlamaCppError("LLAMA_OUTPUT_TOKEN_LIMIT")

        content = result.get("content")

        if not isinstance(content, str) or not content.strip():
            raise LlamaCppError("INVALID_LLAMA_COMPLETION")

        try:
            size = len(content.encode("utf-8"))

        except UnicodeEncodeError:
            raise LlamaCppError("INVALID_LLAMA_COMPLETION_ENCODING") from None

        if size > request.max_response_bytes:
            raise LlamaCppError("LLAMA_COMPLETION_TOO_LARGE")

        return content

    async def _execute(
        self,
        request: ProviderRequest,
        *,
        completion: bool,
    ) -> str | int:
        try:
            async with asyncio.timeout(request.timeout_seconds):
                async with httpx.AsyncClient(
                    base_url=self._base_url,
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=None,
                    headers={"Accept-Encoding": "identity"},
                ) as client:
                    tokens = await self._prepare_tokens(
                        client,
                        request,
                    )

                    if not completion:
                        return len(tokens)

                    return await self._generate(
                        client,
                        request,
                        tokens,
                    )

        except httpx.TimeoutException:
            raise TimeoutError("LLAMA_REQUEST_TIMEOUT") from None

        except httpx.HTTPError:
            raise LlamaCppError("LLAMA_TRANSPORT_FAILURE") from None

    def count_input_tokens(
        self,
        request: ProviderRequest,
    ) -> int:
        return cast(
            int,
            asyncio.run(
                self._execute(
                    request,
                    completion=False,
                )
            ),
        )

    def generate(
        self,
        request: ProviderRequest,
    ) -> str:
        return cast(
            str,
            asyncio.run(
                self._execute(
                    request,
                    completion=True,
                )
            ),
        )
