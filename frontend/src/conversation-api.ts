import { z } from 'zod'
import { ApiError, conversationApi, makeTurnInput, type createApi } from './api'
import type { Language } from './domain'

type Request = ReturnType<typeof createApi>

export const conversationTitle = z.string().trim()
  .min(1)
  .max(150)
  .refine(value => !/[\u0000-\u001f\u007f\u2028\u2029]/.test(value))

export const conversationSummarySchema = z.object({
  id: z.string().uuid(),
  workspace_id: z.string().uuid(),
  title: z.string().min(1).max(150),
  created_at: z.iso.datetime({ offset: true }),
  updated_at: z.iso.datetime({ offset: true }),
})

export const conversationListSchema = z.object({
  items: z.array(conversationSummarySchema).max(100),
  next_cursor: z.string().min(1).max(512).nullable(),
})

export const sourceCitationSchema = z.object({
  citation_id: z.string().regex(/^S(?:[1-9]|1[0-9]|20)$/),
  document_id: z.string().uuid(),
  original_filename: z.string().min(1).max(255),
  page_number: z.number().int().min(1).max(500),
  chunk_index: z.number().int().min(1).max(20000),
  start_char: z.number().int().min(0).lt(200000),
  end_char: z.number().int().min(1).max(200000),
  offset_basis: z.literal('normalized_page_text'),
  text_source: z.enum(['native', 'ocr']),
  normalization_status: z.enum(['usable', 'review']),
}).refine(value => value.end_char > value.start_char, 'Invalid citation offsets')

export const evidenceReferenceSchema = z.object({
  citation_id: z.string().regex(/^S(?:[1-9]|1[0-9]|20)$/),
  quote: z.string().min(1).max(1200),
})

export const answerClaimSchema = z.object({
  text: z.string().min(1).max(1200),
  evidence: z.array(evidenceReferenceSchema).min(1).max(20),
})

export const generationResponseSchema = z.object({
  status: z.enum(['answered', 'insufficient_evidence']),
  claims: z.array(answerClaimSchema).max(12),
  citations: z.array(sourceCitationSchema).max(20),
  answer: z.string().nullable(),
}).refine(
  value => value.status === 'answered' ? value.claims.length > 0 : value.claims.length === 0 && value.answer === null,
  'Invalid generation status state',
)

export const turnStatusSchema = z.enum([
  'processing',
  'answered',
  'insufficient_evidence',
  'failed',
  'redacted',
])

export const turnErrorCodeSchema = z.enum([
  'GENERATION_FAILED',
  'GENERATION_UNAVAILABLE',
  'GENERATION_TIMEOUT',
  'TURN_LEASE_EXPIRED',
  'SOURCE_UNAVAILABLE',
  'SOURCE_DELETED',
])

export const conversationTurnSchema = z.object({
  id: z.string().uuid(),
  workspace_id: z.string().uuid(),
  conversation_id: z.string().uuid(),
  client_request_id: z.string().uuid(),
  sequence_number: z.number().int().positive(),
  question: z.string().min(1).max(4000),
  answer_language: z.enum(['auto', 'en', 'bn', 'hi']),
  status: turnStatusSchema,
  response: generationResponseSchema.nullable(),
  error_code: turnErrorCodeSchema.nullable(),
  created_at: z.iso.datetime({ offset: true }),
  completed_at: z.iso.datetime({ offset: true }).nullable(),
}).refine(
  value => value.status === 'redacted' || value.status === 'failed' ? value.response === null : true,
  'Redacted or failed turn must not include response',
).refine(
  value => value.status === 'processing' ? value.response === null && value.completed_at === null : value.completed_at !== null,
  'Invalid turn completion state',
)

export const conversationTurnListSchema = z.object({
  items: z.array(conversationTurnSchema).max(100),
  next_before_sequence: z.number().int().positive().nullable(),
})

export type ConversationSummary = z.infer<typeof conversationSummarySchema>
export type ConversationList = z.infer<typeof conversationListSchema>
export type SourceCitation = z.infer<typeof sourceCitationSchema>
export type AnswerClaim = z.infer<typeof answerClaimSchema>
export type GenerationResponse = z.infer<typeof generationResponseSchema>
export type ConversationTurn = z.infer<typeof conversationTurnSchema>
export type ConversationTurnList = z.infer<typeof conversationTurnListSchema>

function assertWorkspace(workspaceId: string) {
  return z.string().uuid().parse(workspaceId)
}

function assertConversation(workspaceId: string, conversationId: string) {
  return [assertWorkspace(workspaceId), z.string().uuid().parse(conversationId)] as const
}

export async function listConversations(
  request: Request,
  workspaceId: string,
  options: { limit?: number; cursor?: string | null } = {},
  signal?: AbortSignal,
) {
  const wsId = assertWorkspace(workspaceId)
  const search = new URLSearchParams({ limit: String(options.limit ?? 20) })
  if (options.cursor) search.set('cursor', options.cursor)
  const result = await conversationApi(request, wsId).list(conversationListSchema, search, signal)
  if (result.data.items.some(item => item.workspace_id !== wsId)) {
    throw new Error('CONVERSATION_SCOPE_MISMATCH')
  }
  return result.data
}

export async function createConversation(
  request: Request,
  workspaceId: string,
  title = 'New conversation',
) {
  const wsId = assertWorkspace(workspaceId)
  const result = await conversationApi(request, wsId).create(
    { title: conversationTitle.parse(title) },
    conversationSummarySchema,
  )
  if (result.data.workspace_id !== wsId) {
    throw new Error('CONVERSATION_SCOPE_MISMATCH')
  }
  return result.data
}

export async function readConversation(
  request: Request,
  workspaceId: string,
  conversationId: string,
  signal?: AbortSignal,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const result = await conversationApi(request, wsId).read(convId, conversationSummarySchema, signal)
  if (result.data.workspace_id !== wsId || result.data.id !== convId) {
    throw new Error('CONVERSATION_SCOPE_MISMATCH')
  }
  return result.data
}

export async function renameConversation(
  request: Request,
  workspaceId: string,
  conversationId: string,
  title: string,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const result = await conversationApi(request, wsId).rename(
    convId,
    { title: conversationTitle.parse(title) },
    conversationSummarySchema,
  )
  if (result.data.workspace_id !== wsId || result.data.id !== convId) {
    throw new Error('CONVERSATION_SCOPE_MISMATCH')
  }
  return result.data
}

export async function deleteConversation(
  request: Request,
  workspaceId: string,
  conversationId: string,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const result = await conversationApi(request, wsId).remove(convId, z.undefined())
  if (result.status !== 204) {
    throw new Error('INVALID_CONVERSATION_DELETE_RESPONSE')
  }
}

export async function listTurns(
  request: Request,
  workspaceId: string,
  conversationId: string,
  options: { limit?: number; beforeSequence?: number | null } = {},
  signal?: AbortSignal,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const search = new URLSearchParams({ limit: String(options.limit ?? 20) })
  if (options.beforeSequence != null) {
    search.set('before_sequence', String(options.beforeSequence))
  }
  const result = await conversationApi(request, wsId).listTurns(
    convId,
    conversationTurnListSchema,
    search,
    signal,
  )
  if (result.data.items.some(item => item.workspace_id !== wsId || item.conversation_id !== convId)) {
    throw new Error('TURN_SCOPE_MISMATCH')
  }
  return result.data
}

export async function submitTurn(
  request: Request,
  workspaceId: string,
  conversationId: string,
  params: {
    query: string
    language: Language
    documentIds: string[]
    clientRequestId: string
  },
  signal?: AbortSignal,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const payload = makeTurnInput(
    params.query,
    params.language,
    params.documentIds,
    params.clientRequestId,
  )
  const result = await conversationApi(request, wsId).submit(
    convId,
    payload,
    conversationTurnSchema,
    signal,
  )
  if (result.data.workspace_id !== wsId || result.data.conversation_id !== convId) {
    throw new Error('TURN_SCOPE_MISMATCH')
  }
  return result
}

export async function readTurn(
  request: Request,
  workspaceId: string,
  conversationId: string,
  turnId: string,
  signal?: AbortSignal,
) {
  const [wsId, convId] = assertConversation(workspaceId, conversationId)
  const validTurnId = z.string().uuid().parse(turnId)
  const result = await conversationApi(request, wsId).readTurn(
    convId,
    validTurnId,
    conversationTurnSchema,
    signal,
  )
  if (
    result.data.workspace_id !== wsId ||
    result.data.conversation_id !== convId ||
    result.data.id !== validTurnId
  ) {
    throw new Error('TURN_SCOPE_MISMATCH')
  }
  return result
}

export function isRetryableTurnError(error: unknown): boolean {
  if (error instanceof ApiError) {
    return error.status === 503 || error.status === 429 || error.status === 408
  }
  return error instanceof TypeError
}

export function quotesForCitation(turn: ConversationTurn, citationId: string): string[] {
  if (!turn.response || turn.status !== 'answered') return []
  const seen = new Set<string>()
  const quotes: string[] = []
  for (const claim of turn.response.claims) {
    for (const ev of claim.evidence) {
      if (ev.citation_id === citationId && !seen.has(ev.quote)) {
        seen.add(ev.quote)
        quotes.push(ev.quote)
      }
    }
  }
  return quotes
}
