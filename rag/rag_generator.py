import inspect
import os
import re

_CITATION_RE = re.compile(r"\[Source\s+(\d+(?:\s*,\s*\d+)*)\]", re.IGNORECASE)
_SECRET_ECHO_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{35}|sk-[0-9A-Za-z]{20,}|ghp_[0-9A-Za-z]{36}|AKIA[0-9A-Z]{16}"
    r"|-----BEGIN (?:RSA |EC )?PRIVATE KEY-----.*?-----END (?:RSA |EC )?PRIVATE KEY-----"
    r"|Bearer\s+[A-Za-z0-9\-._~+/]{20,}=*)",
    re.DOTALL,
)
_SCRIPT_TAG_RE = re.compile(r"<\s*script\b[^>]*>.*?<\s*/\s*script\s*>", re.IGNORECASE | re.DOTALL)
_UNSAFE_URL_RE = re.compile(r"\((?:javascript|data\s*:\s*text/html):[^)]*\)", re.IGNORECASE)


def sanitize_output_and_citations(answer: str, sources: list[dict]) -> str:
    """Strip secret echoes, dangerous markup/URLs, and fabricated [Source N] citations."""
    cleaned = _SECRET_ECHO_RE.sub("[REDACTED]", answer)
    for env_name in ("GOOGLE_API_KEY", "DOCUMIND_API_TOKEN"):
        secret = os.getenv(env_name, "").strip()
        if len(secret) >= 8 and secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _SCRIPT_TAG_RE.sub("", cleaned)
    cleaned = _UNSAFE_URL_RE.sub("(#)", cleaned)

    valid_ranks = {int(s["rank"]) for s in sources if isinstance(s.get("rank"), int)}

    def _replace(match: re.Match) -> str:
        kept = [int(n.strip()) for n in match.group(1).split(",") if n.strip().isdigit() and int(n.strip()) in valid_ranks]
        if not kept:
            return ""
        return " ".join(f"[Source {rank}]" for rank in kept)

    cleaned = _CITATION_RE.sub(_replace, cleaned)
    return re.sub(r"  +", " ", cleaned).strip()


class RAGGenerator:
    """Orchestrates retrieval, context building, prompt fencing, and LLM generation."""

    def __init__(self, retriever, context_builder, prompt_template, llm_manager):
        if retriever is None:
            raise ValueError("Retriever cannot be None.")
        if context_builder is None:
            raise ValueError("Context builder cannot be None.")
        if prompt_template is None:
            raise ValueError("Prompt template cannot be None.")
        if llm_manager is None:
            raise ValueError("LLM manager cannot be None.")

        self.retriever = retriever
        self.context_builder = context_builder
        self.prompt_template = prompt_template
        self.llm_manager = llm_manager

    @staticmethod
    def _validate(query: str, top_k: int, score_threshold: float) -> str:
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Query cannot be empty.")
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be greater than 0.")
        if not isinstance(score_threshold, (int, float)) or not 0 <= score_threshold <= 1:
            raise ValueError("score_threshold must be between 0 and 1.")
        return cleaned

    def generate_answer(
        self,
        query: str,
        top_k: int = 5,
        score_threshold: float = 0.35,
        source_filter: str | None = None,
    ):
        cleaned_query = self._validate(query, top_k, score_threshold)

        retrieved_documents = self.retriever.retrieve(
            query=cleaned_query,
            top_k=top_k,
            score_threshold=score_threshold,
            document_filter=source_filter,
        )
        if not retrieved_documents:
            return {
                "answer": "I could not find the answer in the provided documents.",
                "sources": [],
            }

        context_result = self.context_builder.build_context(retrieved_documents)
        context = context_result.get("context", "")
        sources = context_result.get("sources", [])
        if not context:
            return {
                "answer": "I could not find the answer in the provided documents.",
                "sources": [],
            }

        sys_instr = getattr(self.prompt_template, "system_instruction", None)
        gen_sig = inspect.signature(self.llm_manager.generate_response)
        supports_sys = "system_instruction" in gen_sig.parameters
        build_sig = inspect.signature(self.prompt_template.build_prompt)
        if supports_sys and "include_system" in build_sig.parameters:
            prompt = self.prompt_template.build_prompt(
                query=cleaned_query,
                context=context,
                include_system=False,
            )
            answer = self.llm_manager.generate_response(prompt, system_instruction=sys_instr)
        else:
            prompt = self.prompt_template.build_prompt(query=cleaned_query, context=context)
            answer = self.llm_manager.generate_response(prompt)

        text = str(answer).strip() if answer is not None else ""
        if not text:
            return {"answer": "I could not generate an answer.", "sources": sources}

        return {
            "answer": sanitize_output_and_citations(text, sources),
            "sources": sources,
        }
