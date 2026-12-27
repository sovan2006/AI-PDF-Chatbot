import json
from unittest.mock import MagicMock
from uuid import uuid4

from app.generation.evidence_engine import (
    MAX_CANDIDATES,
    EvidenceEngine,
    prepare_candidates,
)
from app.generation.prompt import PreparedPrompt, build_generation_prompt
from app.generation.settings import GenerationSettings
from app.retrieval.lexical import MAX_LEXICAL_TERMS, filtered_or_query
from app.schemas.generation import GenerationRequest
from app.schemas.retrieval_response import (
    RetrievalResponse,
    RetrievedPassage,
    SourceCitation,
)


def _passage(index: int, text: str) -> RetrievedPassage:
    return RetrievedPassage(
        citation=SourceCitation(
            citation_id=f"S{index}",
            document_id=uuid4(),
            original_filename=f"doc-{index}.pdf",
            page_number=index,
            chunk_index=1,
            start_char=0,
            end_char=len(text),
            text_source="native",
            normalization_status="usable",
        ),
        text=text,
        token_count=max(1, len(text.split())),
        rrf_score=1.0 / (60 + index),
        dense_rank=index,
    )


def _prepared(*texts: str) -> PreparedPrompt:
    passages = tuple(_passage(i, text) for i, text in enumerate(texts, start=1))
    retrieval = RetrievalResponse(
        profile_id="0" * 64,
        dense_candidate_count=len(passages),
        sparse_candidate_count=0,
        passages=passages,
        total_tokens=sum(p.token_count for p in passages),
        token_budget=2048,
    )
    return build_generation_prompt(
        GenerationRequest(query="Test query", answer_language="en"),
        retrieval,
        extractive_only=True,
    )


def test_filtered_or_query_truncates_and_deduplicates_instead_of_dropping(caplog):
    session = MagicMock()
    lexemes = [f"term{i}" for i in range(MAX_LEXICAL_TERMS + 20)] + ["term0", "the"]
    session.execute.return_value.scalar_one.return_value = lexemes

    query = filtered_or_query(session, "ignored")

    assert query is not None
    assert any(
        "sparse_lexical_terms_truncated" in rec.message for rec in caplog.records
    )


def test_prepare_candidates_deduplicates_and_caps_when_truncating(caplog):
    text = "Repeated sentence. " + " ".join(f"Unique {i}." for i in range(80))
    prepared = _prepared(text, "Repeated sentence.")

    candidates = prepare_candidates(prepared, truncate=True)

    assert len(candidates) == MAX_CANDIDATES
    assert len({c.text for c in candidates}) == MAX_CANDIDATES
    assert any("evidence_candidates_capped" in rec.message for rec in caplog.records)


def test_prepare_candidates_logs_skipped_invalid_sentences(caplog):
    prepared = _prepared("[S1] valid sentence here.")

    candidates = prepare_candidates(prepared, truncate=True)

    assert len(candidates) == 0
    assert any("evidence_candidates_skipped" in rec.message for rec in caplog.records)


def test_evidence_engine_trims_lowest_ranked_passages_on_select_overflow():
    p1 = "The battery capacity is 5000 mAh."
    p2 = "Extra background context sentence number two."
    prepared = _prepared(p1, p2)
    request = GenerationRequest(
        query="What is the battery capacity?",
        answer_language="en",
    )

    provider = MagicMock()
    provider.generate.side_effect = [
        json.dumps({"selected_id": 1}),
        json.dumps({"verdict": "accept"}),
    ]

    def count_tokens(req):
        # Force overflow while both passages are present; fit once trimmed to p1.
        return 3900 if p2 in req.prompt.user else 200

    engine = EvidenceEngine(
        provider,
        GenerationSettings(_env_file=None, enabled=True, max_output_tokens=256),
        context_window_tokens=4096,
        count_input_tokens=count_tokens,
        safety_margin_tokens=128,
    )

    response = engine.generate(prepared, request, authorize=lambda: None)

    assert response.status == "answered"
    assert response.claims[0].text == p1
    assert response.citations[0].citation_id == "S1"


def test_evidence_engine_trims_verify_sources_keeping_proposed_passage():
    p1 = "The battery capacity is 5000 mAh."
    p2 = "The warranty duration is 24 months."
    prepared = _prepared(p1, p2)
    request = GenerationRequest(
        query="What is the warranty duration?",
        answer_language="en",
    )

    provider = MagicMock()
    provider.generate.side_effect = [
        json.dumps({"selected_id": 2}),
        json.dumps({"verdict": "accept"}),
    ]

    def count_tokens(req):
        # Select fits both passages; Verify overflows only when p1 is still included.
        if '"all_sources"' in req.prompt.user and p1 in req.prompt.user:
            return 3900
        return 200

    engine = EvidenceEngine(
        provider,
        GenerationSettings(_env_file=None, enabled=True, max_output_tokens=256),
        context_window_tokens=4096,
        count_input_tokens=count_tokens,
        safety_margin_tokens=128,
    )

    response = engine.generate(prepared, request, authorize=lambda: None)

    assert response.status == "answered"
    assert response.claims[0].text == p2
    assert response.citations[0].citation_id == "S2"
