from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_schema import worker_factory as worker_factory
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk

from app.db.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    Workspace,
)
from app.db.models.ingestion_job import IngestionJob
from app.schemas.generation import (
    AnswerClaim,
    EvidenceReference,
    GenerationResponse,
)
from app.schemas.retrieval_response import SourceCitation
from app.services.conversation_sources import (
    ConversationSourceUnavailable,
    validate_answer_sources,
)

QUOTE = "Machine learning improves retrieval."
SOURCE_TEXT = f"Prefix {QUOTE} বাংলা हिंदी suffix."


@pytest.fixture
def source_case(auth_case):
    factory = auth_case.factory

    with factory.begin() as session:
        document = create_document(
            session,
            workspace_id=auth_case.workspace_id,
        )

        foreign = create_document(session)

        add_sparse_chunk(
            session,
            document,
            1,
            SOURCE_TEXT,
        )

        add_sparse_chunk(
            session,
            document,
            2,
            SOURCE_TEXT,
        )

        add_sparse_chunk(
            session,
            foreign,
            1,
            SOURCE_TEXT,
        )

        case = SimpleNamespace(
            factory=factory,
            workspace_id=auth_case.workspace_id,
            document_id=document.id,
            foreign_id=foreign.id,
            foreign_workspace=foreign.workspace_id,
            filename=document.original_filename,
        )

    try:
        yield case

    finally:
        with factory.begin() as session:
            session.execute(
                delete(Document).where(
                    Document.id.in_([case.document_id, case.foreign_id])
                )
            )

            session.execute(
                delete(Workspace).where(Workspace.id == case.foreign_workspace)
            )


def make_citation(case, **overrides):
    values = {
        "citation_id": "S1",
        "document_id": case.document_id,
        "original_filename": case.filename,
        "page_number": 1,
        "chunk_index": 1,
        "start_char": 0,
        "end_char": len(SOURCE_TEXT),
        "text_source": "native",
        "normalization_status": "usable",
    }

    values.update(overrides)

    return SourceCitation(**values)


def make_response(case, quote=QUOTE, **overrides):
    citation = make_citation(
        case,
        **overrides,
    )

    return GenerationResponse(
        status="answered",
        claims=(
            AnswerClaim(
                text=QUOTE,
                evidence=(
                    EvidenceReference(
                        citation_id=citation.citation_id,
                        quote=quote,
                    ),
                ),
            ),
        ),
        citations=(citation,),
    )


def validate(case, response, **kwargs):
    with case.factory.begin() as session:
        validate_answer_sources(
            session,
            case.workspace_id,
            response,
            **kwargs,
        )


def assert_unavailable(case, response, **kwargs):
    with pytest.raises(
        ConversationSourceUnavailable,
        match="^SOURCE_UNAVAILABLE$",
    ):
        validate(case, response, **kwargs)


@pytest.mark.parametrize("partial", [False, True])
def test_valid_source(source_case, partial):
    case = source_case

    overrides = {}

    if partial:
        start = SOURCE_TEXT.index(QUOTE)

        overrides = {
            "start_char": start,
            "end_char": start + len(QUOTE),
        }

    response = make_response(case, **overrides)

    validate(
        case,
        response,
        document_ids=[case.document_id],
    )


def test_abstention_needs_no_sources(source_case):
    response = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )

    validate(source_case, response)


def test_invalid_response(source_case):
    with pytest.raises(
        ValueError,
        match="^INVALID_GENERATION_RESPONSE$",
    ):
        validate(source_case, None)


def test_document_filter_enforced(source_case):
    case = source_case

    assert_unavailable(
        case,
        make_response(case),
        document_ids=[uuid4()],
    )


@pytest.mark.parametrize("target", ["foreign", "unknown"])
def test_unavailable_document(source_case, target):
    case = source_case

    document_id = case.foreign_id if target == "foreign" else uuid4()

    assert_unavailable(
        case,
        make_response(
            case,
            document_id=document_id,
        ),
    )


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_document_status_enforced(source_case, status):
    case = source_case

    with case.factory.begin() as session:
        session.execute(
            update(Document)
            .where(Document.id == case.document_id)
            .values(status=status)
        )

    assert_unavailable(case, make_response(case))


@pytest.mark.parametrize("job_state", ["missing", "queued"])
def test_ingestion_status_enforced(source_case, job_state):
    case = source_case

    with case.factory.begin() as session:
        if job_state == "missing":
            session.execute(
                delete(IngestionJob).where(IngestionJob.document_id == case.document_id)
            )
        else:
            session.execute(
                update(IngestionJob)
                .where(IngestionJob.document_id == case.document_id)
                .values(
                    status="queued",
                    attempts=0,
                    finished_at=None,
                )
            )

    assert_unavailable(case, make_response(case))


@pytest.mark.parametrize(
    "changes",
    [
        {"original_filename": "incorrect.pdf"},
        {"page_number": 3},
        {"chunk_index": 3},
        {"chunk_index": 2},
        {"end_char": len(SOURCE_TEXT) + 1},
        {"text_source": "ocr"},
        {"normalization_status": "review"},
    ],
)
def test_invalid_citation_metadata(source_case, changes):
    assert_unavailable(
        source_case,
        make_response(source_case, **changes),
    )


def test_fabricated_quote_rejected(source_case):
    assert_unavailable(
        source_case,
        make_response(
            source_case,
            quote="Fabricated source text.",
        ),
    )


def test_quote_outside_cited_range_rejected(source_case):
    assert_unavailable(
        source_case,
        make_response(
            source_case,
            start_char=0,
            end_char=6,
        ),
    )


def test_changed_normalized_page_rejected(source_case):
    case = source_case

    with case.factory.begin() as session:
        session.execute(
            update(DocumentPage)
            .where(
                DocumentPage.document_id == case.document_id,
                DocumentPage.page_number == 1,
            )
            .values(
                normalized_text="X" * len(SOURCE_TEXT),
            )
        )

    assert_unavailable(case, make_response(case))


def test_invalid_chunk_digest_rejected(source_case):
    case = source_case

    with case.factory.begin() as session:
        session.execute(
            update(DocumentChunk)
            .where(
                DocumentChunk.document_id == case.document_id,
                DocumentChunk.chunk_index == 1,
            )
            .values(sha256="0" * 64)
        )

    assert_unavailable(case, make_response(case))


def test_multiple_citations(source_case):
    case = source_case

    first = make_citation(case)

    second = make_citation(
        case,
        citation_id="S2",
        page_number=2,
        chunk_index=2,
    )

    response = GenerationResponse(
        status="answered",
        claims=(
            AnswerClaim(
                text=QUOTE,
                evidence=(
                    EvidenceReference(
                        citation_id="S1",
                        quote=QUOTE,
                    ),
                    EvidenceReference(
                        citation_id="S2",
                        quote=QUOTE,
                    ),
                ),
            ),
        ),
        citations=(first, second),
    )

    validate(case, response)
