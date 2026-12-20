# LLM Evaluation Report

- **Mocked / Contract Tests (EXECUTED):** `LLMManager` init, missing key error, empty response fallback, TimeoutError wrap (no retry/backoff — BUG-027), prompt template validation, indirect prompt injection payload flow (BUG-010).
- **Live Gemini Evaluation (`gemini-3.1-flash-lite`):** **BLOCKED / NOT RUN** — no approved live `GOOGLE_API_KEY` or API budget. Faithfulness, groundedness, answer correctness, hallucination rate, citation accuracy, abstention accuracy, token usage, and cost/query remain unmeasured.
