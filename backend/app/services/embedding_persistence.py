import hashlib
import math
from collections.abc import Sequence

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.db.models import (
    DocumentChunk,
    DocumentChunkEmbedding,
    EmbeddingProfile,
)
from app.embeddings.engine import EmbeddedSegment
from app.embeddings.profile import (
    EMBEDDING_PROFILE,
    EmbeddingProfileSpec,
)
from app.embeddings.segmentation import EmbeddingSegment
from app.services.embedding_queue import (
    EmbeddingJobClaim,
    active_job,
)
from app.services.ingestion_queue import database_now

MAX_EMBEDDING_SEGMENTS = 512


class _LeaseLostError(Exception):
    pass


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_text(
    session: Session,
    claim: EmbeddingJobClaim,
) -> str:
    text = session.scalar(
        select(DocumentChunk.text).where(
            DocumentChunk.document_id == claim.document_id,
            DocumentChunk.chunk_index == claim.chunk_index,
            DocumentChunk.sha256 == claim.chunk_sha256,
        )
    )

    if text is None:
        raise ValueError("EMBEDDING_SOURCE_NOT_FOUND")

    if digest(text) != claim.chunk_sha256:
        raise ValueError("CHUNK_CHECKSUM_MISMATCH")

    return text


def load_claimed_chunk(
    session: Session,
    claim: EmbeddingJobClaim,
) -> str | None:
    if active_job(session, claim) is None:
        return None

    return _source_text(session, claim)


def validate_profile(
    session: Session,
    claim: EmbeddingJobClaim,
    profile: EmbeddingProfileSpec,
) -> None:
    if profile.profile_id != claim.profile_id:
        raise ValueError("EMBEDDING_PROFILE_MISMATCH")

    stored = session.get(
        EmbeddingProfile,
        claim.profile_id,
        populate_existing=True,
    )

    if stored is None:
        raise ValueError("EMBEDDING_PROFILE_NOT_FOUND")

    for field, expected in profile.database_values().items():
        if getattr(stored, field) != expected:
            raise ValueError("EMBEDDING_PROFILE_METADATA_MISMATCH")


def prepare_embedding_records(
    text: str,
    claim: EmbeddingJobClaim,
    results: Sequence[EmbeddedSegment],
    profile: EmbeddingProfileSpec = EMBEDDING_PROFILE,
) -> list[dict[str, object]]:
    if (
        not isinstance(results, Sequence)
        or not 1 <= len(results) <= MAX_EMBEDDING_SEGMENTS
    ):
        raise ValueError("INVALID_EMBEDDING_SEGMENT_COUNT")

    if not text or len(text) > 4000:
        raise ValueError("INVALID_EMBEDDING_SOURCE_TEXT")

    if digest(text) != claim.chunk_sha256:
        raise ValueError("CHUNK_CHECKSUM_MISMATCH")

    if profile.profile_id != claim.profile_id:
        raise ValueError("EMBEDDING_PROFILE_MISMATCH")

    records = []

    previous_start = -1
    previous_end = 0

    for index, result in enumerate(results, start=1):
        if not isinstance(result, EmbeddedSegment):
            raise ValueError("INVALID_EMBEDDING_RESULT")

        segment = result.segment

        if not isinstance(segment, EmbeddingSegment):
            raise ValueError("INVALID_EMBEDDING_SEGMENT")

        if type(segment.segment_index) is not int or segment.segment_index != index:
            raise ValueError("INVALID_EMBEDDING_SEGMENT_INDEX")

        if (
            type(segment.start_char) is not int
            or type(segment.end_char) is not int
            or not 0 <= segment.start_char < segment.end_char <= len(text)
        ):
            raise ValueError("INVALID_EMBEDDING_SEGMENT_OFFSETS")

        if (
            segment.start_char <= previous_start
            or segment.start_char > previous_end
            or segment.end_char <= previous_end
        ):
            raise ValueError("INVALID_EMBEDDING_SEGMENT_COVERAGE")

        expected_text = text[segment.start_char : segment.end_char]

        if segment.text != expected_text:
            raise ValueError("INVALID_EMBEDDING_SEGMENT_TEXT")

        if segment.sha256 != digest(expected_text):
            raise ValueError("INVALID_EMBEDDING_SEGMENT_CHECKSUM")

        if (
            type(segment.token_count) is not int
            or not 1 <= segment.token_count <= profile.segment_token_budget
        ):
            raise ValueError("INVALID_EMBEDDING_TOKEN_COUNT")

        vector = result.vector

        if (
            not isinstance(vector, Sequence)
            or isinstance(vector, (str, bytes))
            or len(vector) != profile.dimensions
        ):
            raise ValueError("INVALID_EMBEDDING_DIMENSIONS")

        if any(type(value) not in (int, float) for value in vector):
            raise ValueError("INVALID_EMBEDDING_VALUES")

        try:
            values = [float(value) for value in vector]
        except (ValueError, OverflowError):
            raise ValueError("INVALID_EMBEDDING_VALUES") from None

        if not all(math.isfinite(value) for value in values):
            raise ValueError("INVALID_NON_FINITE_EMBEDDING")

        if not 0.999 <= math.hypot(*values) <= 1.001:
            raise ValueError("INVALID_EMBEDDING_NORM")

        records.append(
            {
                "document_id": claim.document_id,
                "chunk_index": claim.chunk_index,
                "chunk_sha256": claim.chunk_sha256,
                "profile_id": claim.profile_id,
                "segment_index": segment.segment_index,
                "segment_sha256": segment.sha256,
                "start_char": segment.start_char,
                "end_char": segment.end_char,
                "token_count": segment.token_count,
                "embedding": values,
            }
        )

        previous_start = segment.start_char
        previous_end = segment.end_char

    if previous_end != len(text):
        raise ValueError("INCOMPLETE_EMBEDDING_COVERAGE")

    return records


def persist_embeddings(
    session: Session,
    claim: EmbeddingJobClaim,
    results: Sequence[EmbeddedSegment],
    *,
    profile: EmbeddingProfileSpec = EMBEDDING_PROFILE,
) -> bool:
    try:
        with session.begin_nested():
            job = active_job(session, claim)

            if job is None:
                return False

            validate_profile(session, claim, profile)

            text = _source_text(session, claim)

            records = prepare_embedding_records(
                text,
                claim,
                results,
                profile,
            )

            session.execute(
                delete(DocumentChunkEmbedding).where(
                    DocumentChunkEmbedding.document_id == claim.document_id,
                    DocumentChunkEmbedding.chunk_index == claim.chunk_index,
                    DocumentChunkEmbedding.profile_id == claim.profile_id,
                )
            )

            session.execute(
                insert(DocumentChunkEmbedding),
                records,
            )

            session.flush()

            job = active_job(session, claim)

            if job is None:
                raise _LeaseLostError()

            now = database_now(session)

            if job.lease_expires_at is None or job.lease_expires_at <= now:
                raise _LeaseLostError()

            job.status = "succeeded"
            job.finished_at = now
            job.last_error_code = None
            job.lease_token = None
            job.lease_expires_at = None

            session.flush()

    except _LeaseLostError:
        return False

    return True
