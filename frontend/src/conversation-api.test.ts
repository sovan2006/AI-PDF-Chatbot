// @vitest-environment node

import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createApi } from './api'
import {
  conversationListSchema,
  conversationTurnSchema,
  isRetryableTurnError,
  listConversations,
  quotesForCitation,
  submitTurn,
} from './conversation-api'

const wsId = '550e8400-e29b-41d4-a716-446655440000'
const convId = '550e8400-e29b-41d4-a716-446655440001'
const turnId = '550e8400-e29b-41d4-a716-446655440002'
const docId = '550e8400-e29b-41d4-a716-446655440003'
const reqId = '550e8400-e29b-41d4-a716-446655440004'

const answeredTurn = {
  id: turnId,
  workspace_id: wsId,
  conversation_id: convId,
  client_request_id: reqId,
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
    answer: 'The battery capacity is 5000 mAh. [S1]',
  },
  error_code: null,
  created_at: '2026-12-27T10:00:00Z',
  completed_at: '2026-12-27T10:00:05Z',
}

afterEach(() => vi.unstubAllGlobals())

describe('conversation API contracts', () => {
  it('accepts valid answered turn and extracts citation quotes', () => {
    const parsed = conversationTurnSchema.parse(answeredTurn)
    expect(quotesForCitation(parsed, 'S1')).toEqual(['The battery capacity is 5000 mAh.'])
  })

  it('rejects redacted turn with leaked response payload', () => {
    expect(conversationTurnSchema.safeParse({
      ...answeredTurn,
      status: 'redacted',
      error_code: 'SOURCE_DELETED',
    }).success).toBe(false)
  })

  it('rejects foreign workspace conversation list', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      new Response(JSON.stringify({
        items: [{
          id: convId,
          workspace_id: docId,
          title: 'Foreign',
          created_at: '2026-12-27T10:00:00Z',
          updated_at: '2026-12-27T10:00:00Z',
        }],
        next_cursor: null,
      })),
    ))

    await expect(listConversations(createApi(async () => 'token'), wsId)).rejects.toThrow(
      'CONVERSATION_SCOPE_MISMATCH',
    )
  })

  it('preserves client_request_id on submit', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify(answeredTurn), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await submitTurn(createApi(async () => 'token'), wsId, convId, {
      query: 'What is the battery capacity?',
      language: 'en',
      documentIds: [docId],
      clientRequestId: reqId,
    })

    expect(result.data.id).toBe(turnId)
    const sentBody = JSON.parse(String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body))
    expect(sentBody.client_request_id).toBe(reqId)
    expect(sentBody.document_ids).toEqual([docId])
  })

  it('classifies retryable errors safely', () => {
    expect(isRetryableTurnError(new ApiError(503, null, '1'))).toBe(true)
    expect(isRetryableTurnError(new ApiError(429, null, '2'))).toBe(true)
    expect(isRetryableTurnError(new ApiError(408, null, null))).toBe(true)
    expect(isRetryableTurnError(new TypeError('network'))).toBe(true)
    expect(isRetryableTurnError(new ApiError(403, null, null))).toBe(false)
    expect(isRetryableTurnError(new ApiError(422, null, null))).toBe(false)
    expect(conversationListSchema.safeParse({ items: [], next_cursor: null }).success).toBe(true)
  })
})
