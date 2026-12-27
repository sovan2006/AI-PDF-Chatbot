// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from './api'
import { ConnectedDocuments } from './ConnectedDocuments'

const wsId = '550e8400-e29b-41d4-a716-446655440000'
const docId = '550e8400-e29b-41d4-a716-446655440001'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderDocs(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(
    <QueryClientProvider client={client}>
      <ConnectedDocuments
        subject="user-1"
        workspaceId={wsId}
        role="owner"
        request={createApi(async () => 'token')}
      />
    </QueryClientProvider>,
  )
}

describe('ConnectedDocuments', () => {
  it('allows retrying upload after failure and after Refresh', async () => {
    const emptyList = { items: [], limit: 20, offset: 0, has_more: false }
    const createdDoc = {
      id: docId,
      workspace_id: wsId,
      uploaded_by: null,
      original_filename: 'paper.pdf',
      content_type: 'application/pdf',
      size_bytes: 9,
      sha256: 'a'.repeat(64),
      status: 'stored',
      created_at: '2026-12-27T10:00:00Z',
      updated_at: '2026-12-27T10:00:00Z',
    }
    const processing = {
      document_id: docId,
      workspace_id: wsId,
      storage_status: 'stored',
      ingestion_status: 'queued',
      status: 'ingestion_queued',
      page_count: 0,
      chunk_count: 0,
      embedded_chunks: 0,
      queued_embeddings: 0,
      running_embeddings: 0,
      failed_embeddings: 0,
    }

    let uploadAttempts = 0
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (init?.method === 'POST') {
        uploadAttempts += 1
        if (uploadAttempts === 1) {
          return new Response(JSON.stringify({ detail: 'Unavailable' }), { status: 503 })
        }
        return new Response(JSON.stringify(createdDoc), { status: 201 })
      }
      if (url.endsWith('/processing')) {
        return new Response(JSON.stringify(processing), { status: 200 })
      }
      return new Response(JSON.stringify(uploadAttempts >= 2 ? { ...emptyList, items: [createdDoc] } : emptyList), { status: 200 })
    })

    renderDocs(fetchMock)

    const fileInput = await screen.findByLabelText('Choose PDF')
    const pdf = new File(['%PDF-1.4\n'], 'paper.pdf', { type: 'application/pdf' })
    fireEvent.change(fileInput, { target: { files: [pdf] } })

    const uploadButton = screen.getByRole('button', { name: 'Upload PDF' })
    fireEvent.click(uploadButton)

    await screen.findByText(/temporarily unavailable/i)

    // Refresh clears upload error state so button returns cleanly and remains enabled.
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))

    const retryButton = await screen.findByRole('button', { name: 'Upload PDF' })
    expect((retryButton as HTMLButtonElement).disabled).toBe(false)

    fireEvent.click(retryButton)
    await waitFor(() => expect(uploadAttempts).toBe(2))
    await screen.findByText(/uploaded successfully/i)
  })
})
