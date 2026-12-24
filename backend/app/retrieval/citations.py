from app.retrieval.hybrid import ContextSearchResult
from app.schemas.retrieval_response import (
    RetrievalResponse,
    RetrievedPassage,
    SourceCitation,
)


def build_retrieval_response(
    result: ContextSearchResult,
) -> RetrievalResponse:
    passages = tuple(
        RetrievedPassage(
            citation=SourceCitation(
                citation_id=f"S{index}",
                document_id=passage.document_id,
                original_filename=passage.original_filename,
                page_number=passage.page_number,
                chunk_index=passage.chunk_index,
                start_char=passage.start_char,
                end_char=passage.end_char,
                text_source=passage.text_source,
                normalization_status=passage.normalization_status,
            ),
            text=passage.text,
            token_count=passage.token_count,
            rrf_score=passage.rrf_score,
            dense_rank=passage.dense_rank,
            sparse_rank=passage.sparse_rank,
        )
        for index, passage in enumerate(
            result.context.passages,
            start=1,
        )
    )

    return RetrievalResponse(
        profile_id=result.retrieval.profile_id,
        dense_candidate_count=(result.retrieval.dense_candidate_count),
        sparse_candidate_count=(result.retrieval.sparse_candidate_count),
        passages=passages,
        total_tokens=result.context.total_tokens,
        token_budget=result.context.token_budget,
    )
