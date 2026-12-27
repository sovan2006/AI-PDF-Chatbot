from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models.document import Document
from app.documents.chunking import (
    DocumentChunk,
    chunk_document,
)
from app.documents.download import (
    DownloadIntegrityError,
    DownloadTicket,
)
from app.documents.extraction import (
    ExtractionLimits,
    PDFExtractionError,
)
from app.documents.ingestion import (
    ProcessedDocument,
    process_stored_document,
)
from app.documents.ocr import OCRSettings
from app.documents.ocr_pipeline import OCRPolicy
from app.services.document_chunks import (
    replace_document_chunks,
)
from app.services.document_pages import (
    replace_processed_document_pages,
)
from app.services.ingestion_queue import (
    JobClaim,
    claim_next_job,
    complete_job,
    fail_job,
)
from app.storage.base import (
    DocumentStorage,
    InvalidStorageKey,
    InvalidStorageSize,
    StorageError,
    StorageNotFound,
    document_storage_key,
)
from app.workers.heartbeat import LeaseHeartbeat

DEFAULT_WORKER_LEASE_SECONDS = 600

WorkerStatus = Literal[
    "idle",
    "succeeded",
    "failed",
    "retry_queued",
    "lease_lost",
]


class _LeaseLostError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class WorkerResult:
    status: WorkerStatus
    job_id: UUID | None = None
    document_id: UUID | None = None
    error_code: str | None = None


def _failure_result(
    claim: JobClaim,
    error_code: str,
    retryable: bool,
) -> WorkerResult:
    return WorkerResult(
        status=(
            "retry_queued"
            if retryable and claim.attempt < claim.max_attempts
            else "failed"
        ),
        job_id=claim.job_id,
        document_id=claim.document_id,
        error_code=error_code,
    )


def _lease_lost(claim: JobClaim) -> WorkerResult:
    return WorkerResult(
        status="lease_lost",
        job_id=claim.job_id,
        document_id=claim.document_id,
        error_code="INGESTION_LEASE_LOST",
    )


def _record_failure(
    session_factory: sessionmaker[Session],
    claim: JobClaim,
    *,
    error_code: str,
    retryable: bool,
) -> WorkerResult:
    with session_factory.begin() as session:
        if not fail_job(
            session,
            claim,
            error_code=error_code,
            retryable=retryable,
        ):
            return _lease_lost(claim)

    return _failure_result(claim, error_code, retryable)


def _finalize_processed(
    session_factory: sessionmaker[Session],
    claim: JobClaim,
    result: ProcessedDocument,
    chunks: tuple[DocumentChunk, ...],
) -> WorkerResult:
    """Persist pages, chunks and job outcome atomically."""

    try:
        with session_factory.begin() as session:
            if not replace_processed_document_pages(
                session,
                claim,
                result.pages,
            ):
                raise _LeaseLostError

            decision = result.decision

            if decision.succeeded:
                if not chunks:
                    raise ValueError("MISSING_CHUNK_PLAN")

                if not replace_document_chunks(
                    session,
                    claim,
                    chunks,
                ):
                    raise _LeaseLostError

                if not complete_job(session, claim):
                    raise _LeaseLostError

                outcome = WorkerResult(
                    status="succeeded",
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                )

            else:
                if decision.error_code is None:
                    raise ValueError("Missing processing error code")

                if not fail_job(
                    session,
                    claim,
                    error_code=decision.error_code,
                    retryable=decision.retryable,
                ):
                    raise _LeaseLostError

                outcome = _failure_result(
                    claim,
                    decision.error_code,
                    decision.retryable,
                )

    except _LeaseLostError:
        return _lease_lost(claim)

    return outcome


def _classify_processing_error(
    error: Exception,
) -> tuple[str, bool]:
    if isinstance(error, DownloadIntegrityError):
        return "DOCUMENT_INTEGRITY_FAILED", False

    if isinstance(error, StorageNotFound):
        return "STORAGE_OBJECT_NOT_FOUND", False

    if isinstance(error, (InvalidStorageKey, InvalidStorageSize)):
        return "INVALID_STORAGE_METADATA", False

    if isinstance(error, (StorageError, BotoCoreError, ClientError)):
        return "STORAGE_UNAVAILABLE", True

    if isinstance(error, PDFExtractionError):
        code = getattr(error, "code", None) or str(error)

        if code not in (
            "EXTRACTION_TIMEOUT",
            "EXTRACTION_UNAVAILABLE",
            "PDF_SIZE_LIMIT",
            "EMPTY_PDF",
            "INVALID_EXTRACTION_RESPONSE",
        ):
            code = "PDF_EXTRACTION_FAILED"

        return code, code in (
            "EXTRACTION_TIMEOUT",
            "EXTRACTION_UNAVAILABLE",
        )

    if isinstance(error, ValueError):
        return "NORMALIZATION_FAILED", False

    if isinstance(error, OSError):
        return "INGESTION_IO_ERROR", True

    raise TypeError("Unsupported processing error")


def run_once(
    session_factory: sessionmaker[Session],
    storage: DocumentStorage,
    *,
    workspace_id: UUID | None = None,
    lease_seconds: int = DEFAULT_WORKER_LEASE_SECONDS,
    max_size_bytes: int | None = None,
) -> WorkerResult:
    """Claim and process at most one queued document."""

    # Transaction 1: claim job and snapshot document metadata.
    with session_factory.begin() as session:
        claim = claim_next_job(
            session,
            workspace_id=workspace_id,
            lease_seconds=lease_seconds,
        )

        if claim is None:
            return WorkerResult(status="idle")

        document = session.get(
            Document,
            claim.document_id,
        )

        if (
            document is None
            or document.workspace_id != claim.workspace_id
            or document.status != "stored"
        ):
            raise RuntimeError("CLAIM_DOCUMENT_MISMATCH")

        ticket = DownloadTicket(
            storage_key=document.storage_key,
            filename=document.original_filename,
            size_bytes=document.size_bytes,
            sha256=document.sha256,
        )

    expected_key = document_storage_key(
        claim.workspace_id,
        claim.document_id,
    )

    if ticket.storage_key != expected_key:
        return _record_failure(
            session_factory,
            claim,
            error_code="STORAGE_KEY_MISMATCH",
            retryable=False,
        )

    result: ProcessedDocument | None = None
    chunks: tuple[DocumentChunk, ...] = ()
    failure: tuple[str, bool] | None = None

    # Process outside database locks while renewing the lease.
    with LeaseHeartbeat(
        session_factory,
        claim,
        lease_seconds=lease_seconds,
    ) as heartbeat:
        try:
            if max_size_bytes is not None:
                result = process_stored_document(
                    storage,
                    ticket,
                    limits=ExtractionLimits(max_size_bytes=max_size_bytes),
                    policy=OCRPolicy(
                        settings=OCRSettings(
                            languages=("eng", "ben", "hin"),
                            max_pdf_bytes=max_size_bytes,
                        )
                    ),
                )
            else:
                result = process_stored_document(
                    storage,
                    ticket,
                )

        except (
            DownloadIntegrityError,
            StorageError,
            PDFExtractionError,
            BotoCoreError,
            ClientError,
            ValueError,
            OSError,
        ) as error:
            failure = _classify_processing_error(error)

        else:
            if result is not None and result.decision.succeeded and not heartbeat.lost:
                try:
                    chunks = chunk_document(result.pages)
                except ValueError:
                    failure = ("CHUNKING_FAILED", False)

    # Heartbeat is stopped before starting finalization.
    if heartbeat.lost:
        return _lease_lost(claim)

    if failure is not None:
        error_code, retryable = failure

        return _record_failure(
            session_factory,
            claim,
            error_code=error_code,
            retryable=retryable,
        )

    if result is None:
        raise RuntimeError("Missing processing result")

    return _finalize_processed(
        session_factory,
        claim,
        result,
        chunks,
    )
