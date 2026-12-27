import { z } from 'zod'
import type { createApi } from './api'

export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024

export const documentStatus = z.enum([
  'pending',
  'stored',
  'failed',
  'deleting',
])

export const documentSchema = z.object({
  id: z.string().uuid(),
  workspace_id: z.string().uuid(),
  uploaded_by: z.string().uuid().nullable(),
  original_filename: z.string().min(1),
  content_type: z.literal('application/pdf'),
  size_bytes: z.number().int().nonnegative(),
  sha256: z.string().regex(/^[a-f0-9]{64}$/),
  status: documentStatus,
  created_at: z.iso.datetime({ offset: true }),
  updated_at: z.iso.datetime({ offset: true }),
})

export const documentListSchema = z.object({
  items: z.array(documentSchema),
  limit: z.number().int().min(1).max(100),
  offset: z.number().int().min(0).max(10000),
  has_more: z.boolean(),
})

export type DocumentRecord = z.infer<typeof documentSchema>

type Request = ReturnType<typeof createApi>

export function documentPath(workspaceId: string) {
  const id = z.string().uuid().parse(workspaceId)
  return `/workspaces/${encodeURIComponent(id)}/documents`
}

export function validateUpload(
  file: Pick<File, 'name' | 'type' | 'size'>,
): string | null {
  const name = file.name.normalize('NFC')

  if (
    !name.toLowerCase().endsWith('.pdf') ||
    (file.type && file.type !== 'application/pdf')
  ) {
    return 'Only PDF documents are supported.'
  }

  if (
    name !== name.trim() ||
    name.startsWith('.') ||
    name.startsWith('-') ||
    name.includes('..') ||
    !/^[\p{L}\p{N}\p{M} _().-]+$/u.test(name) ||
    new TextEncoder().encode(name).length > 255
  ) {
    return 'Rename this PDF using a valid filename.'
  }

  if (file.size <= 0) {
    return 'The PDF is empty.'
  }

  if (file.size > MAX_UPLOAD_BYTES) {
    return 'The PDF exceeds the 25 MiB upload limit.'
  }

  return null
}

export async function listDocuments(
  request: Request,
  workspaceId: string,
  offset = 0,
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({
    limit: '20',
    offset: String(offset),
    sort: 'newest',
  })

  const response = await request(
    `${documentPath(workspaceId)}?${query}`,
    documentListSchema,
    { signal },
  )

  if (
    response.data.items.some(
      document => document.workspace_id !== workspaceId,
    )
  ) {
    throw new Error('DOCUMENT_WORKSPACE_MISMATCH')
  }

  return response.data
}

export async function uploadDocument(
  request: Request,
  workspaceId: string,
  file: File,
  signal?: AbortSignal,
) {
  const validation = validateUpload(file)

  if (validation) {
    throw new Error(validation)
  }

  const header = await file.slice(0, 1024).text()

  if (!header.includes('%PDF-')) {
    throw new Error('INVALID_PDF_HEADER')
  }

  const query = new URLSearchParams({
    filename: file.name.normalize('NFC'),
  })

  const response = await request(
    `${documentPath(workspaceId)}?${query}`,
    documentSchema,
    {
      method: 'POST',
      rawPdf: file,
      signal,
    },
  )

  if (
    response.status !== 201 ||
    response.data.workspace_id !== workspaceId
  ) {
    throw new Error('INVALID_UPLOAD_RESPONSE')
  }

  return response.data
}
