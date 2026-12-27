from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.document import DocumentStatus

ProcessingStatus = Literal[
    "storage_pending",
    "storage_failed",
    "deleting",
    "ingestion_not_queued",
    "ingestion_queued",
    "ingesting",
    "ingestion_failed",
    "no_text",
    "awaiting_embeddings",
    "embedding",
    "embedding_failed",
    "indexed",
]

IngestionStatus = Literal[
    "not_queued",
    "queued",
    "running",
    "succeeded",
    "failed",
]


class DocumentProcessingResponse(BaseModel):
    document_id: UUID
    workspace_id: UUID
    storage_status: DocumentStatus
    ingestion_status: IngestionStatus
    status: ProcessingStatus
    page_count: int = Field(ge=0)
    chunk_count: int = Field(ge=0)
    embedded_chunks: int = Field(ge=0)
    queued_embeddings: int = Field(ge=0)
    running_embeddings: int = Field(ge=0)
    failed_embeddings: int = Field(ge=0)
