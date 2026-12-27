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

export const documentSort = z.enum(['newest', 'oldest', 'name_asc', 'size_desc'])
export type DocumentSort = z.infer<typeof documentSort>
export type DocumentStatus = z.infer<typeof documentStatus>

export type ListDocumentsOptions = {
  offset?: number
  limit?: number
  search?: string
  status?: DocumentStatus
  sort?: DocumentSort
}

export async function listDocuments(
  request: Request,
  workspaceId: string,
  offsetOrOptions: number | ListDocumentsOptions = 0,
  signal?: AbortSignal,
) {
  const options: ListDocumentsOptions = typeof offsetOrOptions === 'number'
    ? { offset: offsetOrOptions }
    : offsetOrOptions

  const query = new URLSearchParams({
    limit: String(options.limit ?? 20),
    offset: String(options.offset ?? 0),
    sort: options.sort ?? 'newest',
  })

  const trimmedSearch = options.search?.trim()
  if (trimmedSearch) {
    query.set('search', trimmedSearch)
  }

  if (options.status) {
    query.set('status', options.status)
  }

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

export async function readDocument(
  request: Request,
  workspaceId: string,
  documentId: string,
  signal?: AbortSignal,
) {
  const id = z.string().uuid().parse(documentId)

  const response = await request(
    `${documentPath(workspaceId)}/${id}`,
    documentSchema,
    { signal },
  )

  if (response.data.workspace_id !== workspaceId || response.data.id !== id) {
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

export async function downloadDocument(
  request: Request,
  workspaceId: string,
  document: DocumentRecord,
  signal?: AbortSignal,
) {
  if (
    document.workspace_id !== workspaceId ||
    document.status !== 'stored' ||
    !Number.isSafeInteger(document.size_bytes) ||
    document.size_bytes <= 0 ||
    document.size_bytes > 100 * 1024 * 1024
  ) {
    throw new Error('INVALID_DOWNLOAD_DOCUMENT')
  }

  const id = z.string().uuid().parse(document.id)

  const response = await request(
    `${documentPath(workspaceId)}/${id}/download`,
    z.instanceof(Uint8Array),
    {
      pdfResponseBytes: document.size_bytes,
      signal,
    },
  )

  const bytes = new Uint8Array(response.data)

  const digest = await crypto.subtle.digest(
    'SHA-256',
    bytes,
  )

  const checksum = Array.from(new Uint8Array(digest))
    .map(value => value.toString(16).padStart(2, '0'))
    .join('')

  if (checksum !== document.sha256) {
    throw new Error('PDF_CHECKSUM_MISMATCH')
  }

  signal?.throwIfAborted()

  return new Blob([bytes], {
    type: 'application/pdf',
  })
}

export async function deleteDocument(
  request: Request,
  workspaceId: string,
  documentId: string,
  signal?: AbortSignal,
) {
  const id = z.string().uuid().parse(documentId)

  const response = await request(
    `${documentPath(workspaceId)}/${id}`,
    z.undefined(),
    {
      method: 'DELETE',
      signal,
    },
  )

  if (response.status !== 204) {
    throw new Error('INVALID_DELETE_RESPONSE')
  }
}

export function savePdf(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')

  anchor.href = url
  anchor.download = filename
  anchor.rel = 'noopener'

  try {
    anchor.click()
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 30000)
  }
}
