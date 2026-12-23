import hashlib
import os
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    Workspace,
)
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.documents.normalization import normalize_pages
from app.documents.ocr_pipeline import ProcessedPage
from app.services.document_pages import replace_processed_document_pages
from app.services.ingestion_queue import (
    claim_next_job,
    complete_job,
    enqueue_job,
)
from app.storage.base import document_storage_key

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)

SAMPLE_TEXT = "DocuMind AI বাংলা हिंदी"

SAMPLE_SHA256 = hashlib.sha256(SAMPLE_TEXT.encode("utf-8")).hexdigest()


@pytest.fixture(scope="module")
def chunk_engine():
    settings = DatabaseSettings()

    url = make_url(settings.database_url.get_secret_value())

    assert url.host in {"localhost", "127.0.0.1"}
    assert url.database == "documind"
    assert url.username == "documind_app"

    engine = build_engine(settings)

    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session(chunk_engine):
    factory = build_session_factory(chunk_engine)

    with factory() as db_session:
        try:
            yield db_session
        finally:
            db_session.rollback()


@pytest.fixture
def document(session):
    workspace = Workspace(
        id=uuid4(),
        name="Chunk Schema Integration Test",
    )

    session.add(workspace)
    session.flush()

    document_id = uuid4()

    document = Document(
        id=document_id,
        workspace_id=workspace.id,
        original_filename="chunk-test.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256="a" * 64,
        storage_key=document_storage_key(
            workspace.id,
            document_id,
        ),
        status="stored",
    )

    session.add(document)
    session.flush()

    job_id = enqueue_job(
        session,
        document.id,
    )

    claim = claim_next_job(
        session,
        workspace_id=workspace.id,
    )

    assert claim is not None
    assert claim.job_id == job_id

    normalized_pages = normalize_pages(
        [
            (1, SAMPLE_TEXT),
            (2, SAMPLE_TEXT),
        ]
    )

    pages = tuple(
        ProcessedPage(
            page_number=page.page_number,
            raw_text=SAMPLE_TEXT,
            normalized_text=page.text,
            normalization_status=page.quality.status,
            text_source="native",
            ocr_status="not_required",
        )
        for page in normalized_pages
    )

    assert all(page.normalized_text == SAMPLE_TEXT for page in pages)

    assert replace_processed_document_pages(
        session,
        claim,
        pages,
    )

    assert complete_job(
        session,
        claim,
    )

    return document


def make_chunk(document_id, **overrides):
    values = {
        "document_id": document_id,
        "chunk_index": 1,
        "page_number": 1,
        "page_chunk_index": 1,
        "start_char": 0,
        "end_char": len(SAMPLE_TEXT),
        "text": SAMPLE_TEXT,
        "sha256": SAMPLE_SHA256,
        "text_source": "native",
        "normalization_status": "usable",
        "chunking_version": 1,
    }

    values.update(overrides)

    return DocumentChunk(**values)


def read_chunks(session, document_id):
    return session.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .order_by(DocumentChunk.chunk_index)
    ).all()


def test_multilingual_chunk_roundtrip(
    session,
    document,
):
    chunk = make_chunk(document.id)

    session.add(chunk)
    session.flush()

    session.expire_all()

    rows = read_chunks(
        session,
        document.id,
    )

    assert len(rows) == 1

    saved = rows[0]

    assert saved.text == SAMPLE_TEXT
    assert saved.sha256 == SAMPLE_SHA256
    assert saved.start_char == 0

    assert saved.end_char == len(SAMPLE_TEXT)
    assert saved.page_number == 1
    assert saved.chunking_version == 1
    assert saved.created_at is not None

    actual_length = session.scalar(
        select(func.char_length(DocumentChunk.text)).where(
            DocumentChunk.document_id == document.id,
            DocumentChunk.chunk_index == 1,
        )
    )

    assert actual_length == len(SAMPLE_TEXT)


def test_existing_document_without_chunks(
    session,
    document,
):
    assert (
        read_chunks(
            session,
            document.id,
        )
        == []
    )


def test_identical_text_on_different_pages(
    session,
    document,
):
    session.add_all(
        [
            make_chunk(document.id),
            make_chunk(
                document.id,
                chunk_index=2,
                page_number=2,
            ),
        ]
    )

    session.flush()

    chunks = read_chunks(
        session,
        document.id,
    )

    assert len(chunks) == 2
    assert chunks[0].sha256 == chunks[1].sha256

    assert [chunk.page_number for chunk in chunks] == [1, 2]


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        (
            {"chunk_index": 0},
            "valid_chunk_index",
        ),
        (
            {"chunk_index": 20001},
            "valid_chunk_index",
        ),
        (
            {"page_number": 0},
            "valid_page_number",
        ),
        (
            {"page_number": 501},
            "valid_page_number",
        ),
        (
            {"page_chunk_index": 0},
            "valid_page_chunk_index",
        ),
        (
            {"page_chunk_index": 20001},
            "valid_page_chunk_index",
        ),
        (
            {
                "start_char": -1,
                "end_char": len(SAMPLE_TEXT) - 1,
            },
            "valid_offsets",
        ),
        (
            {
                "start_char": 200000,
                "end_char": 200000 + len(SAMPLE_TEXT),
            },
            "valid_offsets",
        ),
        (
            {"end_char": len(SAMPLE_TEXT) + 1},
            "valid_text_length",
        ),
        (
            {
                "text": "A" * 4001,
                "end_char": 4001,
            },
            "valid_text_length",
        ),
        (
            {"sha256": "invalid-checksum"},
            "valid_sha256",
        ),
        (
            {"text_source": "unknown"},
            "valid_text_source",
        ),
        (
            {"normalization_status": "empty"},
            "valid_normalization_status",
        ),
        (
            {"chunking_version": 0},
            "valid_chunking_version",
        ),
    ],
)
def test_chunk_database_constraints(
    session,
    document,
    overrides,
    constraint,
):
    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.add(
                make_chunk(
                    document.id,
                    **overrides,
                )
            )

            session.flush()

    assert error.value.orig.diag.constraint_name == f"ck_document_chunks_{constraint}"

    assert not read_chunks(
        session,
        document.id,
    )


@pytest.mark.parametrize(
    "invalid_reference",
    ["document", "page"],
)
def test_chunk_foreign_key_enforced(
    session,
    document,
    invalid_reference,
):
    if invalid_reference == "document":
        chunk = make_chunk(uuid4())
    else:
        chunk = make_chunk(
            document.id,
            page_number=3,
        )

    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.add(chunk)
            session.flush()

    assert (
        error.value.orig.diag.constraint_name
        == "fk_document_chunks_page_document_pages"
    )


def test_duplicate_document_chunk_index(
    session,
    document,
):
    first = make_chunk(document.id)

    session.add(first)
    session.flush()
    session.expunge(first)

    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.add(
                make_chunk(
                    document.id,
                    page_number=2,
                )
            )

            session.flush()

    assert error.value.orig.diag.constraint_name == "pk_document_chunks"

    assert len(read_chunks(session, document.id)) == 1


def test_duplicate_page_chunk_index(
    session,
    document,
):
    session.add(make_chunk(document.id))

    session.flush()

    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.add(
                make_chunk(
                    document.id,
                    chunk_index=2,
                )
            )

            session.flush()

    assert (
        error.value.orig.diag.constraint_name == "uq_document_chunks_page_chunk_index"
    )

    assert len(read_chunks(session, document.id)) == 1


def test_page_deletion_cascades_chunks(
    session,
    document,
):
    document_id = document.id

    session.add_all(
        [
            make_chunk(document_id),
            make_chunk(
                document_id,
                chunk_index=2,
                page_number=2,
            ),
        ]
    )

    session.flush()

    session.execute(
        delete(DocumentPage).where(
            DocumentPage.document_id == document_id,
            DocumentPage.page_number == 1,
        )
    )

    session.flush()

    remaining = read_chunks(
        session,
        document_id,
    )

    assert len(remaining) == 1
    assert remaining[0].page_number == 2


def test_document_deletion_cascades_chunks(
    session,
    document,
):
    document_id = document.id

    session.add(make_chunk(document_id))

    session.flush()

    session.execute(delete(Document).where(Document.id == document_id))

    session.flush()

    assert not read_chunks(
        session,
        document_id,
    )

    remaining_pages = session.scalars(
        select(DocumentPage).where(DocumentPage.document_id == document_id)
    ).all()

    assert remaining_pages == []
