// @vitest-environment node

import {
  describe,
  expect,
  it,
  vi,
  afterEach,
} from 'vitest'

import { createApi } from './api'
import {
  processingSchema,
  embeddingPercent,
  shouldPollProcessing,
  readProcessing,
} from './processing-api'

const workspace = '550e8400-e29b-41d4-a716-446655440000'
const document = '550e8400-e29b-41d4-a716-446655440001'

const record = {
  document_id: document,
  workspace_id: workspace,
  storage_status: 'stored',
  ingestion_status: 'succeeded',
  status: 'indexed',
  page_count: 21,
  chunk_count: 44,
  embedded_chunks: 44,
  queued_embeddings: 0,
  running_embeddings: 0,
  failed_embeddings: 0,
}

afterEach(() => vi.unstubAllGlobals())

describe('document processing', () => {
  it('validates a complete index', () => {
    expect(
      processingSchema.parse(record).status,
    ).toBe('indexed')
  })

  it('rejects impossible counts', () => {
    expect(processingSchema.safeParse({
      ...record,
      embedded_chunks: 45,
    }).success).toBe(false)
  })

  it('rejects falsely indexed documents', () => {
    expect(processingSchema.safeParse({
      ...record,
      embedded_chunks: 20,
    }).success).toBe(false)
  })

  it('calculates progress from actual counts', () => {
    const partial = processingSchema.parse({
      ...record,
      status: 'embedding',
      embedded_chunks: 22,
    })

    expect(embeddingPercent(partial)).toBe(50)
    expect(
      embeddingPercent(processingSchema.parse(record)),
    ).toBe(100)
  })

  it('does not poll terminal statuses', () => {
    expect(shouldPollProcessing('indexed')).toBe(false)
    expect(shouldPollProcessing('ingestion_failed')).toBe(false)
    expect(shouldPollProcessing('embedding')).toBe(true)
    expect(shouldPollProcessing('ingestion_queued')).toBe(true)
  })

  it('loads authenticated processing status', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify(record), {
        status: 200,
      }),
    )

    vi.stubGlobal('fetch', fetchMock)

    const result = await readProcessing(
      createApi(async () => 'test-token'),
      workspace,
      document,
    )

    expect(result.embedded_chunks).toBe(44)

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(
        `/documents/${document}/processing`,
      ),
      expect.objectContaining({
        headers: expect.objectContaining({
          Authorization: 'Bearer test-token',
        }),
      }),
    )
  })

  it('rejects another workspace response', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      new Response(JSON.stringify({
        ...record,
        workspace_id: document,
      })),
    ))

    await expect(readProcessing(
      createApi(async () => 'test-token'),
      workspace,
      document,
    )).rejects.toThrow('PROCESSING_SCOPE_MISMATCH')
  })
})
