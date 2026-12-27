// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from './api'
import type { ConversationTurn } from './conversation-api'
import { ConnectedConversationView } from './ConnectedResearch'

const wsId = '550e8400-e29b-41d4-a716-446655440000'
const convId = '550e8400-e29b-41d4-a716-446655440001'
const docId = '550e8400-e29b-41d4-a716-446655440002'

const conversation = {
  id: convId,
  workspace_id: wsId,
  title: 'Research session',
  created_at: '2026-12-27T10:00:00Z',
  updated_at: '2026-12-27T10:00:00Z',
}

const answeredTurn: ConversationTurn = {
  id: '550e8400-e29b-41d4-a716-446655440010',
  workspace_id: wsId,
  conversation_id: convId,
  client_request_id: '550e8400-e29b-41d4-a716-446655440011',
  sequence_number: 1,
  question: 'What is the battery capacity?',
  answer_language: 'en',
  status: 'answered',
  response: {
    status: 'answered',
    claims: [
      {
        text: 'The battery capacity is 5000 mAh.',
        evidence: [{ citation_id: 'S1', quote: 'The battery capacity is 5000 mAh.' }],
      },
    ],
    citations: [
      {
        citation_id: 'S1',
        document_id: docId,
        original_filename: 'spec.pdf',
        page_number: 2,
        chunk_index: 1,
        start_char: 0,
        end_char: 33,
        offset_basis: 'normalized_page_text',
        text_source: 'native',
        normalization_status: 'usable',
      },
    ],
    answer: 'The battery capacity is 5000 mAh. [S1] <script>alert(1)</script>',
  },
  error_code: null,
  created_at: '2026-12-27T10:00:00Z',
  completed_at: '2026-12-27T10:00:05Z',
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ConnectedConversationView', () => {
  it('routes [S1] citation chip and strips raw HTML in Markdown', () => {
    const onSelectCitation = vi.fn()
    render(
      <ConnectedConversationView
        workspaceId={wsId}
        conversation={conversation}
        turns={[answeredTurn]}
        hasOlder={false}
        loadingOlder={false}
        onLoadOlder={vi.fn()}
        docs={[]}
        scope={[]}
        setScope={vi.fn()}
        onSelectCitation={onSelectCitation}
        onOpenScope={vi.fn()}
        onTurnUpdated={vi.fn()}
        request={createApi(async () => 'token')}
      />,
    )

    expect(document.querySelector('script')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Inspect citation S1, page 2' }))
    expect(onSelectCitation).toHaveBeenCalledWith(answeredTurn, 'S1')
  })

  it('reuses the exact client_request_id when retrying a 503 failure', async () => {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockReturnValue({ matches: true }),
    })

    const sentIds: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body))
      sentIds.push(body.client_request_id)
      if (sentIds.length === 1) {
        return new Response(JSON.stringify({ detail: 'Unavailable' }), {
          status: 503,
          headers: { 'Retry-After': '1' },
        })
      }
      return new Response(JSON.stringify(answeredTurn), { status: 200 })
    }))

    const onTurnUpdated = vi.fn()
    render(
      <ConnectedConversationView
        workspaceId={wsId}
        conversation={conversation}
        turns={[]}
        hasOlder={false}
        loadingOlder={false}
        onLoadOlder={vi.fn()}
        docs={[]}
        scope={[]}
        setScope={vi.fn()}
        onSelectCitation={vi.fn()}
        onOpenScope={vi.fn()}
        onTurnUpdated={onTurnUpdated}
        request={createApi(async () => 'token')}
      />,
    )

    fireEvent.change(screen.getByLabelText('Ask a question about your documents'), {
      target: { value: 'What is the battery capacity?' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send question' }))

    const retryBtn = await screen.findByRole('button', { name: 'Retry with same request ID' })
    fireEvent.click(retryBtn)

    await waitFor(() => expect(onTurnUpdated).toHaveBeenCalledTimes(1))
    expect(sentIds).toHaveLength(2)
    expect(sentIds[0]).toBe(sentIds[1])
  })

  it('never displays response text or citations for redacted turns', () => {
    render(
      <ConnectedConversationView
        workspaceId={wsId}
        conversation={conversation}
        turns={[{
          ...answeredTurn,
          status: 'redacted',
          error_code: 'SOURCE_DELETED',
          response: null,
        }]}
        hasOlder={false}
        loadingOlder={false}
        onLoadOlder={vi.fn()}
        docs={[]}
        scope={[]}
        setScope={vi.fn()}
        onSelectCitation={vi.fn()}
        onOpenScope={vi.fn()}
        onTurnUpdated={vi.fn()}
        request={createApi(async () => 'token')}
      />,
    )

    expect(screen.queryByText(/5000 mAh/)).toBeNull()
    expect(screen.queryByRole('button', { name: /Inspect citation/i })).toBeNull()
    expect(screen.getByText(/deleted/i)).toBeTruthy()
  })
})
