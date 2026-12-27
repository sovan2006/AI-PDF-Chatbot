import { z } from 'zod'
import type { createApi } from './api'
import {
  documentPath,
  documentStatus,
} from './document-api'

export const processingStatus = z.enum([
  'storage_pending',
  'storage_failed',
  'deleting',
  'ingestion_not_queued',
  'ingestion_queued',
  'ingesting',
  'ingestion_failed',
  'no_text',
  'awaiting_embeddings',
  'embedding',
  'embedding_failed',
  'indexed',
])

export const processingSchema = z.object({
  document_id: z.string().uuid(),
  workspace_id: z.string().uuid(),
  storage_status: documentStatus,
  ingestion_status: z.enum([
    'not_queued',
    'queued',
    'running',
    'succeeded',
    'failed',
  ]),
  status: processingStatus,
  page_count: z.number().int().nonnegative(),
  chunk_count: z.number().int().nonnegative(),
  embedded_chunks: z.number().int().nonnegative(),
  queued_embeddings: z.number().int().nonnegative(),
  running_embeddings: z.number().int().nonnegative(),
  failed_embeddings: z.number().int().nonnegative(),
}).refine(
  value => value.embedded_chunks <= value.chunk_count,
  'Invalid embedding counts',
).refine(
  value => value.status !== 'indexed' || (
    value.storage_status === 'stored' &&
    value.ingestion_status === 'succeeded' &&
    value.chunk_count > 0 &&
    value.embedded_chunks === value.chunk_count &&
    value.queued_embeddings === 0 &&
    value.running_embeddings === 0 &&
    value.failed_embeddings === 0
  ),
  'Invalid indexed state',
)

export type ProcessingRecord = z.infer<typeof processingSchema>
export type ProcessingStatus = z.infer<typeof processingStatus>

export async function readProcessing(
  request: ReturnType<typeof createApi>,
  workspaceId: string,
  documentId: string,
  signal?: AbortSignal,
) {
  const id = z.string().uuid().parse(documentId)

  const result = await request(
    `${documentPath(workspaceId)}/${id}/processing`,
    processingSchema,
    { signal },
  )

  if (
    result.data.workspace_id !== workspaceId ||
    result.data.document_id !== documentId
  ) {
    throw new Error('PROCESSING_SCOPE_MISMATCH')
  }

  return result.data
}

export function embeddingPercent(record: ProcessingRecord) {
  if (!record.chunk_count) return null

  return Math.floor(
    record.embedded_chunks / record.chunk_count * 100,
  )
}

export function shouldPollProcessing(status: ProcessingStatus) {
  return [
    'storage_pending',
    'ingestion_not_queued',
    'ingestion_queued',
    'ingesting',
    'awaiting_embeddings',
    'embedding',
  ].includes(status)
}

export const processingLabels: Record<ProcessingStatus, string> = {
  storage_pending: 'Storing PDF',
  storage_failed: 'Storage failed',
  deleting: 'Deleting',
  ingestion_not_queued: 'Awaiting ingestion',
  ingestion_queued: 'Queued for processing',
  ingesting: 'Extracting and processing text',
  ingestion_failed: 'Ingestion failed',
  no_text: 'No searchable text',
  awaiting_embeddings: 'Awaiting embeddings',
  embedding: 'Generating embeddings',
  embedding_failed: 'Embedding failed',
  indexed: 'Indexed',
}
