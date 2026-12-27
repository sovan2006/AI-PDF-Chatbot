// @vitest-environment node

import { describe, expect, it, vi, afterEach } from 'vitest'
import { createApi } from './api'
import {
  validateUpload,
  documentPath,
  documentSchema,
  documentListSchema,
  uploadDocument,
  MAX_UPLOAD_BYTES,
} from './document-api'

const workspace = '550e8400-e29b-41d4-a716-446655440000'

const document = {
  id: '550e8400-e29b-41d4-a716-446655440001',
  workspace_id: workspace,
  uploaded_by: null,
  original_filename: 'research.pdf',
  content_type: 'application/pdf',
  size_bytes: 100,
  sha256: 'a'.repeat(64),
  status: 'stored',
  created_at: '2026-12-27T10:00:00Z',
  updated_at: '2026-12-27T10:00:00Z',
}

afterEach(() => vi.unstubAllGlobals())

describe('connected documents', () => {
  it('accepts PDF metadata', () => {
    expect(documentSchema.parse(document).status).toBe('stored')
  })

  it('rejects invalid status', () => {
    expect(documentSchema.safeParse({
      ...document,
      status: 'indexed',
    }).success).toBe(false)
  })

  it('accepts empty document lists', () => {
    expect(documentListSchema.parse({
      items: [],
      limit: 20,
      offset: 0,
      has_more: false,
    }).items).toEqual([])
  })

  it('rejects invalid workspace IDs', () => {
    expect(() => documentPath('../private')).toThrow()
  })

  it('validates PDF filenames and sizes', () => {
    expect(validateUpload({
      name: 'research.pdf',
      size: 100,
      type: 'application/pdf',
    })).toBeNull()

    for (const filename of ['../abc.pdf', '-abc.pdf', 'abc.exe']) {
      expect(validateUpload({
        name: filename,
        size: 100,
        type: 'application/pdf',
      })).not.toBeNull()
    }

    expect(validateUpload({
      name: 'large.pdf',
      size: MAX_UPLOAD_BYTES + 1,
      type: 'application/pdf',
    })).not.toBeNull()
  })

  it('uploads raw authenticated PDF bytes', async () => {
    const file = new File(
      ['%PDF-1.4\n'],
      'research.pdf',
      { type: 'application/pdf' },
    )

    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify(document), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    vi.stubGlobal('fetch', fetchMock)

    const request = createApi(async () => 'test-token')

    const result = await uploadDocument(
      request,
      workspace,
      file,
    )

    expect(result.id).toBe(document.id)

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(
        `${documentPath(workspace)}?filename=research.pdf`,
      ),
      expect.objectContaining({
        method: 'POST',
        body: file,
        headers: expect.objectContaining({
          Authorization: 'Bearer test-token',
          'Content-Type': 'application/pdf',
        }),
      }),
    )
  })
})
