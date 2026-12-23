"""Real PostgreSQL and local storage ingestion worker integration tests."""

import hashlib
import os
import subprocess
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO
from threading import Event
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from app.db.models import Document, Workspace
from app.db.models.document_chunk import DocumentChunk
from app.db.models.document_page import DocumentPage
from app.db.models.ingestion_job import IngestionJob
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.services.ingestion_queue import (
    claim_next_job,
    database_now,
    enqueue_job,
)
from app.storage.base import StorageError, document_storage_key
from app.storage.local import LocalDocumentStorage
from app.workers import ingestion as worker
from app.workers.cli import WorkerOptions, run_loop
from app.workers.heartbeat import (
    LeaseHeartbeat,
    recover_expired_jobs,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real database integration tests require explicit opt-in.",
)


@dataclass(frozen=True)
class FixtureDocument:
    workspace_id: UUID
    document_id: UUID
    job_id: UUID
    storage_key: str


@pytest.fixture(scope="module")
def worker_factory():
    settings = DatabaseSettings()

    url = make_url(settings.database_url.get_secret_value())

    assert url.host in {"localhost", "127.0.0.1"}
    assert url.database == "documind"
    assert url.username == "documind_app"

    engine = build_engine(settings)

    try:
        yield build_session_factory(engine)
    finally:
        engine.dispose()


@pytest.fixture
def storage(tmp_path):
    return LocalDocumentStorage(
        root=tmp_path / "objects",
        max_size_bytes=25 * 1024 * 1024,
    )


@pytest.fixture
def create_document(worker_factory, storage):
    created = []

    def create(
        pdf,
        *,
        upload=True,
        checksum=None,
        max_attempts=3,
    ):
        workspace_id = uuid4()
        document_id = uuid4()

        key = document_storage_key(
            workspace_id,
            document_id,
        )

        with worker_factory.begin() as session:
            session.add(
                Workspace(
                    id=workspace_id,
                    name=f"Worker integration test {workspace_id}",
                )
            )
            session.flush()

            session.add(
                Document(
                    id=document_id,
                    workspace_id=workspace_id,
                    original_filename="integration-test.pdf",
                    content_type="application/pdf",
                    size_bytes=len(pdf),
                    sha256=checksum or hashlib.sha256(pdf).hexdigest(),
                    storage_key=key,
                    status="stored",
                )
            )
            session.flush()

            job_id = enqueue_job(
                session,
                document_id,
                max_attempts=max_attempts,
            )

        record = FixtureDocument(
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            storage_key=key,
        )

        created.append(record)

        if upload:
            storage.put(
                key,
                BytesIO(pdf),
                size_bytes=len(pdf),
            )

        return record

    try:
        yield create
    finally:
        with worker_factory.begin() as session:
            for record in created:
                session.execute(
                    delete(Document).where(
                        Document.id == record.document_id,
                        Document.workspace_id == record.workspace_id,
                    )
                )

                session.execute(
                    delete(Workspace).where(Workspace.id == record.workspace_id)
                )


def make_native_pdf(*texts):
    writer = PdfWriter()

    for text in texts:
        page = writer.add_blank_page(
            width=612,
            height=792,
        )

        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )

        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )

        lines = text.splitlines()

        commands = ["BT /F1 36 Tf 60 680 Td"]

        for index, line in enumerate(lines):
            if index:
                commands.append("0 -60 Td")

            commands.append(f"({line}) Tj")

        commands.append("ET")

        stream = DecodedStreamObject()
        stream.set_data(" ".join(commands).encode("ascii"))
        page.replace_contents(stream)

    output = BytesIO()
    writer.write(output)

    return output.getvalue()


def build_pdf(objects):
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []

    for number, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))

    xref = len(pdf)
    size = len(objects) + 1

    pdf.extend(b"xref\n0 %d\n" % size)
    pdf.extend(b"0000000000 65535 f \n")

    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)

    pdf.extend(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    )

    return bytes(pdf)


def make_scanned_pdf(tmp_path):
    source = tmp_path / "native-source.pdf"
    prefix = tmp_path / "raster"

    source.write_bytes(make_native_pdf("DOCUMIND AI\nDOCUMENT OCR TEST\nHELLO WORLD"))

    subprocess.run(
        [
            "pdftoppm",
            "-f",
            "1",
            "-l",
            "1",
            "-scale-to",
            "1600",
            "-singlefile",
            str(source),
            str(prefix),
        ],
        check=True,
        timeout=20,
    )

    magic, dimensions, depth, pixels = (
        prefix.with_suffix(".ppm").read_bytes().split(b"\n", 3)
    )

    width, height = map(int, dimensions.split())

    assert magic == b"P6"
    assert depth == b"255"
    assert len(pixels) == width * height * 3

    image = zlib.compress(pixels)

    draw = b"q 612 0 0 792 0 0 cm /Scan Do Q"

    return build_pdf(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R "
                b"/MediaBox [0 0 612 792] "
                b"/Resources << /XObject << /Scan 4 0 R >> >> "
                b"/Contents 5 0 R >>"
            ),
            (
                b"<< /Type /XObject /Subtype /Image "
                b"/Width %d /Height %d "
                b"/ColorSpace /DeviceRGB /BitsPerComponent 8 "
                b"/Filter /FlateDecode /Length %d >>\n"
                b"stream\n%s\nendstream" % (width, height, len(image), image)
            ),
            (b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw)),
        ]
    )


def read_state(factory, record):
    with factory() as session:
        job = session.get(IngestionJob, record.job_id)

        pages = session.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == record.document_id)
            .order_by(DocumentPage.page_number)
        ).all()

        assert job is not None

        return job, pages


def run_document(factory, storage, record):
    return worker.run_once(
        factory,
        storage,
        workspace_id=record.workspace_id,
    )


def expire_lease(factory, record):
    with factory.begin() as session:
        job = session.get(IngestionJob, record.job_id)

        assert job.status == "running"

        job.lease_expires_at = database_now(session) - timedelta(seconds=1)


def make_available(factory, record):
    with factory.begin() as session:
        job = session.get(IngestionJob, record.job_id)

        assert job.status == "queued"

        job.available_at = database_now(session) - timedelta(seconds=1)


def assert_succeeded(job):
    assert job.status == "succeeded"
    assert job.finished_at is not None
    assert job.last_error_code is None
    assert job.lease_token is None
    assert job.lease_expires_at is None


def test_real_native_pdf_ingestion(
    worker_factory,
    storage,
    create_document,
):
    record = create_document(
        make_native_pdf(
            "DOCUMIND AI",
            "RETRIEVAL AUGMENTED GENERATION",
        )
    )

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert job.attempts == 1

    assert len(pages) == 2
    assert [page.page_number for page in pages] == [1, 2]

    assert "DOCUMIND AI" in pages[0].normalized_text
    assert "RETRIEVAL" in pages[1].normalized_text

    for page in pages:
        assert page.raw_text
        assert page.text_source == "native"
        assert page.ocr_status == "not_required"
        assert page.needs_ocr is False

    second_result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert second_result.status == "idle"

    assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_OCR_TESTS") != "1",
    reason="Live OCR requires system dependencies.",
)
def test_real_scanned_pdf_ingestion(
    worker_factory,
    storage,
    create_document,
    tmp_path,
):
    pdf = make_scanned_pdf(tmp_path)

    reader = PdfReader(BytesIO(pdf))

    assert not (reader.pages[0].extract_text() or "").strip()

    record = create_document(pdf)

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert len(pages) == 1

    page = pages[0]

    assert page.text_source == "ocr"
    assert page.ocr_status == "recognized"
    assert page.ocr_text
    assert page.ocr_processed_at is not None
    assert page.needs_ocr is False

    assert "DOCUMIND" in page.normalized_text.upper()
    assert "HELLO WORLD" in page.normalized_text.upper()

    chunks = assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )

    assert all(chunk.text_source == "ocr" for chunk in chunks)


@pytest.mark.parametrize(
    ("upload", "checksum", "error_code"),
    [
        (
            True,
            "0" * 64,
            "DOCUMENT_INTEGRITY_FAILED",
        ),
        (
            False,
            None,
            "STORAGE_OBJECT_NOT_FOUND",
        ),
    ],
)
def test_real_storage_failure(
    worker_factory,
    storage,
    create_document,
    upload,
    checksum,
    error_code,
):
    record = create_document(
        make_native_pdf("DOCUMIND AI"),
        upload=upload,
        checksum=checksum,
    )

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "failed"
    assert result.error_code == error_code

    job, pages = read_state(worker_factory, record)

    assert job.status == "failed"
    assert job.last_error_code == error_code
    assert job.finished_at is not None
    assert job.lease_token is None
    assert not pages


@pytest.mark.parametrize(
    "max_attempts",
    [1, 3],
)
def test_transient_storage_failure(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
    max_attempts,
):
    record = create_document(
        make_native_pdf("DOCUMIND AI"),
        max_attempts=max_attempts,
    )

    def unavailable(*args, **kwargs):
        raise StorageError("Simulated temporary storage failure.")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "open", unavailable)

        result = run_document(
            worker_factory,
            storage,
            record,
        )

    job, pages = read_state(worker_factory, record)

    assert result.error_code == "STORAGE_UNAVAILABLE"
    assert job.last_error_code == "STORAGE_UNAVAILABLE"
    assert job.attempts == 1
    assert job.lease_token is None
    assert not pages

    if max_attempts == 1:
        assert result.status == "failed"
        assert job.status == "failed"
        assert job.finished_at is not None
        return

    assert result.status == "retry_queued"
    assert job.status == "queued"
    assert job.finished_at is None

    make_available(worker_factory, record)

    retry = run_document(
        worker_factory,
        storage,
        record,
    )

    assert retry.status == "succeeded"

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert job.attempts == 2
    assert len(pages) == 1


def test_concurrent_workers_cannot_process_same_job(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("DOCUMIND AI"))

    started = Event()
    release = Event()

    real_process = worker.process_stored_document

    def delayed_process(*args, **kwargs):
        started.set()

        if not release.wait(timeout=20):
            raise RuntimeError("Integration test wait timeout.")

        return real_process(*args, **kwargs)

    monkeypatch.setattr(
        worker,
        "process_stored_document",
        delayed_process,
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            run_document,
            worker_factory,
            storage,
            record,
        )

        try:
            assert started.wait(timeout=10)

            job, pages = read_state(
                worker_factory,
                record,
            )

            assert job.status == "running"
            assert job.attempts == 1
            assert not pages

            second = executor.submit(
                run_document,
                worker_factory,
                storage,
                record,
            )

            assert second.result(timeout=10).status == "idle"

        finally:
            release.set()

        assert first.result(timeout=30).status == "succeeded"

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert job.attempts == 1
    assert len(pages) == 1


def test_real_heartbeat_renews_committed_lease(
    worker_factory,
    create_document,
):
    record = create_document(make_native_pdf("DOCUMIND AI"))

    with worker_factory.begin() as session:
        claim = claim_next_job(
            session,
            workspace_id=record.workspace_id,
            lease_seconds=30,
        )

        assert claim is not None

    original_expiry = claim.lease_expires_at
    renewed = False

    with LeaseHeartbeat(
        worker_factory,
        claim,
        lease_seconds=30,
        interval_seconds=0.1,
    ):
        deadline = time.monotonic() + 5

        while time.monotonic() < deadline:
            job, _ = read_state(
                worker_factory,
                record,
            )

            if job.lease_expires_at > original_expiry:
                renewed = True
                assert job.lease_token == claim.lease_token
                break

            time.sleep(0.05)

    assert renewed


def test_expired_worker_result_cannot_be_persisted(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("DOCUMIND AI"))

    real_process = worker.process_stored_document
    replacement_claims = []

    def process_after_reclaim(*args, **kwargs):
        expire_lease(worker_factory, record)

        recovered = recover_expired_jobs(
            worker_factory,
            workspace_id=record.workspace_id,
            limit=1,
        )

        assert recovered == 1

        make_available(worker_factory, record)

        with worker_factory.begin() as session:
            replacement = claim_next_job(
                session,
                workspace_id=record.workspace_id,
            )

            assert replacement is not None
            replacement_claims.append(replacement)

        return real_process(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(
            worker,
            "process_stored_document",
            process_after_reclaim,
        )

        stale_result = run_document(
            worker_factory,
            storage,
            record,
        )

    assert stale_result.status == "lease_lost"

    job, pages = read_state(worker_factory, record)

    assert job.status == "running"
    assert job.attempts == 2
    assert job.lease_token == replacement_claims[0].lease_token
    assert not pages

    expire_lease(worker_factory, record)

    assert (
        recover_expired_jobs(
            worker_factory,
            workspace_id=record.workspace_id,
            limit=1,
        )
        == 1
    )

    make_available(worker_factory, record)

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert job.attempts == 3
    assert len(pages) == 1


def test_atomic_completion_rolls_back_pages(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("DOCUMIND AI"))

    def reject_completion(session, claim):
        chunks = session.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == claim.document_id)
        ).all()

        assert chunks

        return False

    with monkeypatch.context() as patch:
        patch.setattr(
            worker,
            "complete_job",
            reject_completion,
        )

        result = run_document(
            worker_factory,
            storage,
            record,
        )

    assert result.status == "lease_lost"

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert job.status == "running"
    assert job.finished_at is None
    assert not pages
    assert not read_stored_chunks(
        worker_factory,
        record,
    )


def test_worker_workspace_isolation(
    worker_factory,
    storage,
    create_document,
):
    first = create_document(make_native_pdf("WORKSPACE ONE"))

    second = create_document(make_native_pdf("WORKSPACE TWO"))

    result = run_document(
        worker_factory,
        storage,
        first,
    )

    assert result.status == "succeeded"

    first_job, first_pages = read_state(
        worker_factory,
        first,
    )

    second_job, second_pages = read_state(
        worker_factory,
        second,
    )

    assert_succeeded(first_job)
    assert len(first_pages) == 1

    assert second_job.status == "queued"
    assert second_job.attempts == 0
    assert not second_pages

    assert_chunks_match_pages(
        worker_factory,
        first,
        first_pages,
    )

    assert not read_stored_chunks(
        worker_factory,
        second,
    )

    result = run_document(
        worker_factory,
        storage,
        second,
    )

    assert result.status == "succeeded"

    second_job, second_pages = read_state(
        worker_factory,
        second,
    )

    assert_succeeded(second_job)
    assert len(second_pages) == 1


def test_cli_once_with_real_database(
    worker_factory,
    storage,
    create_document,
):
    record = create_document(make_native_pdf("WORKER CLI INTEGRATION"))

    result = run_loop(
        session_factory=worker_factory,
        storage=storage,
        options=WorkerOptions(
            once=True,
            workspace_id=record.workspace_id,
        ),
        stop=Event(),
    )

    assert result == 0

    job, pages = read_state(worker_factory, record)

    assert_succeeded(job)
    assert len(pages) == 1

    assert "WORKER CLI" in pages[0].normalized_text

    assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )


def read_stored_chunks(factory, record):
    with factory() as session:
        return session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == record.document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()


def assert_chunks_match_pages(factory, record, pages):
    chunks = read_stored_chunks(factory, record)

    assert chunks

    page_map = {page.page_number: page for page in pages}

    assert [chunk.chunk_index for chunk in chunks] == list(range(1, len(chunks) + 1))

    assert {chunk.page_number for chunk in chunks} == set(page_map)

    for chunk in chunks:
        page = page_map[chunk.page_number]

        assert chunk.document_id == record.document_id

        assert chunk.text == page.normalized_text[chunk.start_char : chunk.end_char]

        assert chunk.sha256 == hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()

        assert chunk.text_source == page.text_source

        assert chunk.normalization_status == page.normalization_status

        assert chunk.chunking_version == 1

    return chunks


def test_real_multi_chunk_ingestion(
    worker_factory,
    storage,
    create_document,
):
    text = (
        "DocuMind provides document intelligence and retrieval augmented generation. "
    ) * 40

    record = create_document(make_native_pdf(text))

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert_succeeded(job)

    chunks = assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )

    assert len(chunks) > 1

    assert [chunk.page_chunk_index for chunk in chunks] == list(
        range(1, len(chunks) + 1)
    )


def test_chunk_write_lease_loss_rolls_back_pages(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("ATOMIC CHUNK PERSISTENCE"))

    real_persistence = worker.replace_document_chunks

    def reject_after_write(session, claim, chunks):
        assert real_persistence(
            session,
            claim,
            chunks,
        )

        return False

    monkeypatch.setattr(
        worker,
        "replace_document_chunks",
        reject_after_write,
    )

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "lease_lost"

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert job.status == "running"
    assert job.finished_at is None

    assert not pages

    assert not read_stored_chunks(
        worker_factory,
        record,
    )


def test_chunk_exception_rolls_back_all_writes(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("CHUNK ROLLBACK TEST"))

    real_persistence = worker.replace_document_chunks

    def fail_after_write(session, claim, chunks):
        assert real_persistence(
            session,
            claim,
            chunks,
        )

        raise RuntimeError("Simulated chunk failure")

    monkeypatch.setattr(
        worker,
        "replace_document_chunks",
        fail_after_write,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated chunk failure",
    ):
        run_document(
            worker_factory,
            storage,
            record,
        )

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert job.status == "running"

    assert not pages

    assert not read_stored_chunks(
        worker_factory,
        record,
    )


def test_chunk_generation_failure_is_terminal(
    worker_factory,
    storage,
    create_document,
    monkeypatch,
):
    record = create_document(make_native_pdf("CHUNK GENERATION FAILURE"))

    def invalid_chunks(pages):
        raise ValueError("Invalid chunk plan")

    monkeypatch.setattr(
        worker,
        "chunk_document",
        invalid_chunks,
    )

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "failed"
    assert result.error_code == "CHUNKING_FAILED"

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert job.status == "failed"
    assert job.last_error_code == "CHUNKING_FAILED"
    assert job.lease_token is None
    assert job.finished_at is not None

    assert not pages

    assert not read_stored_chunks(
        worker_factory,
        record,
    )


def test_concurrent_chunk_backfills(
    worker_factory,
    storage,
    create_document,
):
    from app.services.chunk_backfill import backfill_chunks

    record = create_document(make_native_pdf("CONCURRENT CHUNK BACKFILL"))

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    with worker_factory.begin() as session:
        session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == record.document_id)
        )

    def apply_backfill():
        with worker_factory.begin() as session:
            return backfill_chunks(
                session,
                workspace_id=record.workspace_id,
                dry_run=False,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(apply_backfill) for _ in range(2)]

        results = [future.result(timeout=15) for future in futures]

    assert sum(result.backfilled for result in results) == 1

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert_succeeded(job)

    assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )


def test_chunk_backfill_skip_locked(
    worker_factory,
    storage,
    create_document,
):
    from app.services.chunk_backfill import backfill_chunks

    record = create_document(make_native_pdf("BACKFILL LOCK PROTECTION"))

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    with worker_factory.begin() as session:
        session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == record.document_id)
        )

    with worker_factory.begin() as first:
        locked = first.scalar(
            select(Document).where(Document.id == record.document_id).with_for_update()
        )

        assert locked is not None

        with worker_factory.begin() as second:
            result = backfill_chunks(
                second,
                workspace_id=record.workspace_id,
                dry_run=False,
            )

            assert result.scanned == 0
            assert result.backfilled == 0

    with worker_factory.begin() as session:
        result = backfill_chunks(
            session,
            workspace_id=record.workspace_id,
            dry_run=False,
        )

        assert result.backfilled == 1


def chunk_signature(chunk):
    return (
        chunk.chunk_index,
        chunk.page_number,
        chunk.page_chunk_index,
        chunk.start_char,
        chunk.end_char,
        chunk.text,
        chunk.sha256,
        chunk.text_source,
        chunk.normalization_status,
        chunk.chunking_version,
    )


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_OCR_TESTS") != "1",
    reason="Live OCR requires system dependencies.",
)
def test_mixed_pdf_backfill_equivalence(
    worker_factory,
    storage,
    create_document,
    tmp_path,
):
    from app.services.chunk_backfill import backfill_chunks
    from app.services.document_chunks import plan_document_chunks

    native_text = (
        "DocuMind AI retrieval augmented generation and document intelligence. "
    ) * 30

    writer = PdfWriter()

    for pdf in (
        make_native_pdf(native_text),
        make_scanned_pdf(tmp_path),
    ):
        reader = PdfReader(BytesIO(pdf))

        for page in reader.pages:
            writer.add_page(page)

    output = BytesIO()
    writer.write(output)

    record = create_document(output.getvalue())

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status == "succeeded"

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert_succeeded(job)
    assert len(pages) == 2

    assert pages[0].text_source == "native"
    assert pages[1].text_source == "ocr"

    original_finished_at = job.finished_at
    original_attempts = job.attempts

    original_chunks = assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )

    expected = plan_document_chunks(
        record.document_id,
        pages,
    )

    original_signatures = [chunk_signature(chunk) for chunk in original_chunks]

    assert original_signatures == [chunk_signature(chunk) for chunk in expected]

    assert {chunk.text_source for chunk in original_chunks} == {"native", "ocr"}

    # Simulate a legacy document without chunk records.
    # Only this isolated test document is modified.
    with worker_factory.begin() as session:
        session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == record.document_id)
        )

    with worker_factory.begin() as session:
        dry_run = backfill_chunks(
            session,
            workspace_id=record.workspace_id,
        )

        assert dry_run.eligible == 1
        assert dry_run.chunks_written == 0

    assert not read_stored_chunks(
        worker_factory,
        record,
    )

    with worker_factory.begin() as session:
        applied = backfill_chunks(
            session,
            workspace_id=record.workspace_id,
            dry_run=False,
        )

        assert applied.backfilled == 1
        assert applied.chunks_written == len(expected)

    restored = read_stored_chunks(
        worker_factory,
        record,
    )

    assert [chunk_signature(chunk) for chunk in restored] == original_signatures

    restored_job, restored_pages = read_state(
        worker_factory,
        record,
    )

    assert_succeeded(restored_job)

    assert restored_job.finished_at == original_finished_at
    assert restored_job.attempts == original_attempts

    assert [page.normalized_text for page in restored_pages] == [
        page.normalized_text for page in pages
    ]

    with worker_factory.begin() as session:
        repeated = backfill_chunks(
            session,
            workspace_id=record.workspace_id,
            dry_run=False,
        )

        assert repeated.backfilled == 0

    assert (
        run_document(
            worker_factory,
            storage,
            record,
        ).status
        == "idle"
    )


def test_identical_pdf_cross_workspace_isolation(
    worker_factory,
    storage,
    create_document,
):
    pdf = make_native_pdf("IDENTICAL DOCUMENT DIFFERENT WORKSPACES")

    first = create_document(pdf)
    second = create_document(pdf)

    assert first.workspace_id != second.workspace_id

    assert (
        run_document(
            worker_factory,
            storage,
            first,
        ).status
        == "succeeded"
    )

    assert not read_stored_chunks(
        worker_factory,
        second,
    )

    assert (
        run_document(
            worker_factory,
            storage,
            second,
        ).status
        == "succeeded"
    )

    first_chunks = read_stored_chunks(
        worker_factory,
        first,
    )

    second_chunks = read_stored_chunks(
        worker_factory,
        second,
    )

    assert first_chunks
    assert second_chunks

    assert [chunk_signature(chunk) for chunk in first_chunks] == [
        chunk_signature(chunk) for chunk in second_chunks
    ]

    assert all(chunk.document_id == first.document_id for chunk in first_chunks)

    assert all(chunk.document_id == second.document_id for chunk in second_chunks)


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_OCR_TESTS") != "1",
    reason="Live OCR requires system dependencies.",
)
def test_blank_pdf_does_not_publish_chunks(
    worker_factory,
    storage,
    create_document,
):
    writer = PdfWriter()

    writer.add_blank_page(
        width=612,
        height=792,
    )

    output = BytesIO()
    writer.write(output)

    record = create_document(output.getvalue())

    result = run_document(
        worker_factory,
        storage,
        record,
    )

    assert result.status in {
        "failed",
        "retry_queued",
    }

    job, _ = read_state(
        worker_factory,
        record,
    )

    assert job.status in {
        "failed",
        "queued",
    }

    assert job.last_error_code is not None

    assert not read_stored_chunks(
        worker_factory,
        record,
    )


def test_worker_document_deletion_cascades(
    worker_factory,
    storage,
    create_document,
):
    record = create_document(make_native_pdf("DOCUMENT CASCADE VERIFICATION"))

    assert (
        run_document(
            worker_factory,
            storage,
            record,
        ).status
        == "succeeded"
    )

    job, pages = read_state(
        worker_factory,
        record,
    )

    assert_succeeded(job)

    assert_chunks_match_pages(
        worker_factory,
        record,
        pages,
    )

    # Delete only this fixture document.
    with worker_factory.begin() as session:
        session.execute(
            delete(Document).where(
                Document.id == record.document_id,
                Document.workspace_id == record.workspace_id,
            )
        )

    with worker_factory() as session:
        assert (
            session.get(
                Document,
                record.document_id,
            )
            is None
        )

        assert (
            session.get(
                IngestionJob,
                record.job_id,
            )
            is None
        )

        assert not session.scalars(
            select(DocumentPage).where(DocumentPage.document_id == record.document_id)
        ).all()

        assert not session.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == record.document_id)
        ).all()
