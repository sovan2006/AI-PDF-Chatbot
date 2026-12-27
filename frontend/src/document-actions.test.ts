// @vitest-environment node

import { describe, expect, it, vi, afterEach } from 'vitest'
import { createHash } from 'node:crypto'
import { createApi } from './api'
import {
  downloadDocument,
  deleteDocument,
  type DocumentRecord,
} from './document-api'

const workspace = '550e8400-e29b-41d4-a716-446655440000'
const id = '550e8400-e29b-41d4-a716-446655440001'

const bytes = new TextEncoder().encode('%PDF-1.4\n')

const document: DocumentRecord = {
  id,
  workspace_id: workspace,
  uploaded_by: null,
  original_filename: 'research.pdf',
  content_type: 'application/pdf',
  size_bytes: bytes.length,
  sha256: createHash('sha256').update(bytes).digest('hex'),
  status: 'stored',
  created_at: '2026-12-27T10:00:00Z',
  updated_at: '2026-12-27T10:00:00Z',
}

const request = () => createApi(async () => 'test-token')

function pdfResponse(type = 'application/pdf', data = bytes) {
  return new Response(data, {
    status: 200,
    headers: {
      'Content-Type': type,
      'Content-Length': String(bytes.length),
    },
  })
}

afterEach(() => vi.unstubAllGlobals())

describe('secure document actions', () => {
  it('downloads and verifies PDF bytes', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => pdfResponse()))

    const blob = await downloadDocument(
      request(),
      workspace,
      document,
    )

    expect(blob.type).toBe('application/pdf')
    expect(await blob.text()).toBe('%PDF-1.4\n')
  })

  it('rejects incorrect content type', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      pdfResponse('text/html'),
    ))

    await expect(downloadDocument(
      request(), workspace, document,
    )).rejects.toThrow('INVALID_PDF_RESPONSE')
  })

  it('rejects checksum mismatches', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => pdfResponse()))

    await expect(downloadDocument(
      request(),
      workspace,
      { ...document, sha256: '0'.repeat(64) },
    )).rejects.toThrow('PDF_CHECKSUM_MISMATCH')
  })

  it('rejects foreign workspace downloads', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    await expect(downloadDocument(
      request(),
      workspace,
      { ...document, workspace_id: id },
    )).rejects.toThrow('INVALID_DOWNLOAD_DOCUMENT')

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('rejects oversized download responses', async () => {
    const oversized = new Uint8Array(bytes.length + 1)

    vi.stubGlobal('fetch', vi.fn(async () =>
      pdfResponse('application/pdf', oversized),
    ))

    await expect(downloadDocument(
      request(), workspace, document,
    )).rejects.toThrow('PDF_DOWNLOAD_TOO_LARGE')
  })

  it('performs authenticated document deletion', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(null, { status: 204 }),
    )

    vi.stubGlobal('fetch', fetchMock)

    await deleteDocument(request(), workspace, id)

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(
        `/workspaces/${workspace}/documents/${id}`,
      ),
      expect.objectContaining({
        method: 'DELETE',
        headers: expect.objectContaining({
          Authorization: 'Bearer test-token',
        }),
      }),
    )
  })
})
