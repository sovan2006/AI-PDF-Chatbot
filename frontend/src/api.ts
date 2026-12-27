import { z } from 'zod'
import type { Language } from './domain'

const env = (import.meta as ImportMeta & { env: Record<string, string | boolean | undefined> }).env
export const authConfig = {
  domain: String(env.VITE_AUTH0_DOMAIN ?? ''),
  clientId: String(env.VITE_AUTH0_CLIENT_ID ?? ''),
  audience: String(env.VITE_AUTH0_AUDIENCE ?? ''),
}
export const authConfigured = Object.values(authConfig).every(v => v && !v.startsWith('YOUR_'))
export const demoMode = env.VITE_DOCUMIND_MODE === 'demo' || (env.DEV === true && !authConfigured && env.VITE_DOCUMIND_MODE !== 'connected')
const apiBase = String(env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8001').replace(/\/+$/, '')
const safeErrors: Record<number, string> = {
  401: 'Your session has expired. Sign in again to continue.',
  403: 'You no longer have access to this workspace.',
  404: 'This resource could not be found.',
  409: 'This request conflicts with an existing operation.',
  413: 'This file is too large for the server.',
  422: 'The server could not validate this request.',
  429: 'Too many requests. Wait before trying again.',
  503: 'The document service is temporarily unavailable.',
}
export class ApiError extends Error {
  constructor(public status: number, public requestId: string | null, public retryAfter: string | null) {
    super(safeErrors[status] ?? 'The service could not complete this request.')
  }
}
export const authSessionResponse = z.object({
  status: z.literal('authenticated'),
  issuer: z.string().min(1),
  subject: z.string().min(1),
})

export const turnInput = z.object({
  client_request_id: z.string().uuid(),
  query: z.string().trim().min(1).max(4000),
  answer_language: z.enum(['auto','en','bn','hi']).optional(),
  top_k: z.number().int().min(1).max(20).optional(),
  document_ids: z.array(z.string().uuid()).max(50).optional(),
})
export function makeTurnInput(query: string, language: Language, documentIds: string[], requestId: string = crypto.randomUUID()) {
  return turnInput.parse({ client_request_id: requestId, query, answer_language: language, top_k: 8, ...(documentIds.length ? {document_ids: documentIds} : {}) })
}
const segment = encodeURIComponent
export function conversationPath(workspace: string, conversation?: string, turns = false, turn?: string) {
  return `/workspaces/${segment(workspace)}/conversations${conversation ? `/${segment(conversation)}${turns ? `/turns${turn ? `/${segment(turn)}` : ''}` : ''}` : ''}`
}

async function readPdfResponse(response: Response, expectedBytes: number) {
  const maxBytes = 100 * 1024 * 1024

  if (
    !Number.isSafeInteger(expectedBytes) ||
    expectedBytes <= 0 ||
    expectedBytes > maxBytes ||
    response.status !== 200 ||
    response.headers.get('Content-Type')?.split(';')[0].trim() !== 'application/pdf' ||
    response.headers.get('Content-Length') !== String(expectedBytes) ||
    !response.body
  ) {
    await response.body?.cancel()
    throw new Error('INVALID_PDF_RESPONSE')
  }

  const bytes = new Uint8Array(expectedBytes)
  const reader = response.body.getReader()
  let offset = 0

  try {
    while (true) {
      const { done, value } = await reader.read()

      if (done) break

      if (offset + value.byteLength > expectedBytes) {
        throw new Error('PDF_DOWNLOAD_TOO_LARGE')
      }

      bytes.set(value, offset)
      offset += value.byteLength
    }

    if (offset !== expectedBytes) {
      throw new Error('PDF_SIZE_MISMATCH')
    }

    return bytes
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

export function createApi(getToken: () => Promise<string>) {
  return async function request<T>(path: string, schema: z.ZodType<T>, options: { method?: string; body?: unknown; rawPdf?: Blob; pdfResponseBytes?: number; signal?: AbortSignal; timeoutMs?: number } = {}) {
    if (options.rawPdf !== undefined && options.body !== undefined) {
      throw new Error('Conflicting request bodies')
    }
    const deadline = AbortSignal.timeout(options.timeoutMs ?? (options.rawPdf !== undefined || options.pdfResponseBytes !== undefined ? 120000 : 20000))
    const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline
    const token = await getToken()
    if (!token) throw new ApiError(401, null, null)
    signal.throwIfAborted()
    const response = await fetch(`${apiBase}/api/v1${path}`, {
      method: options.method, signal, cache: 'no-store', redirect: 'error',
      headers: { Authorization: `Bearer ${token}`, ...(options.rawPdf !== undefined ? {'Content-Type': 'application/pdf'} : options.body !== undefined ? {'Content-Type': 'application/json'} : {}) },
      body: options.rawPdf ?? (options.body === undefined ? undefined : JSON.stringify(options.body)),
    })
    if (!response.ok) throw new ApiError(response.status, response.headers.get('X-Request-ID'), response.headers.get('Retry-After'))
    return { data: schema.parse(
      options.pdfResponseBytes !== undefined
        ? await readPdfResponse(response, options.pdfResponseBytes)
        : response.status === 204
          ? undefined
          : await response.json()
    ), status: response.status, retryAfter: response.headers.get('Retry-After') }
  }
}

/** The response codecs and pagination parameters belong to the backend contract.
 * Do not bind these helpers to a live UI until that contract is available. */
export function conversationApi(request: ReturnType<typeof createApi>, workspace: string) {
  const path = (id?: string, turns = false, turn?: string) => conversationPath(workspace, id, turns, turn)
  return {
    list: <T>(schema: z.ZodType<T>, search?: URLSearchParams, signal?: AbortSignal) => request(`${path()}${search?.size ? `?${search}` : ''}`,schema,{signal}),
    create: <T>(body: unknown, schema: z.ZodType<T>, signal?: AbortSignal) => request(path(),schema,{method:'POST',body,signal}),
    read: <T>(id: string,schema: z.ZodType<T>,signal?: AbortSignal) => request(path(id),schema,{signal}),
    rename: <T>(id: string,body: unknown,schema: z.ZodType<T>,signal?: AbortSignal) => request(path(id),schema,{method:'PATCH',body,signal}),
    remove: <T>(id: string,schema: z.ZodType<T>,signal?: AbortSignal) => request(path(id),schema,{method:'DELETE',signal}),
    listTurns: <T>(id: string,schema: z.ZodType<T>,search?: URLSearchParams,signal?: AbortSignal) => request(`${path(id,true)}${search?.size ? `?${search}` : ''}`,schema,{signal}),
    submit: <T>(id: string,body: z.input<typeof turnInput>,schema: z.ZodType<T>,signal?: AbortSignal) => request(path(id,true),schema,{method:'POST',body:turnInput.parse(body),signal,timeoutMs:120000}),
    readTurn: <T>(id: string,turn: string,schema: z.ZodType<T>,signal?: AbortSignal) => request(path(id,true,turn),schema,{signal}),
  }
}

export function retryDelay(value: string | null, now = Date.now()) {
  if (!value) return 2000
  const milliseconds = /^\d+$/.test(value) ? Number(value) * 1000 : Date.parse(value) - now
  return Number.isFinite(milliseconds) ? Math.max(1000, milliseconds) : 2000
}

export async function pollProcessing<T extends {status:string}>(first: {data:T; retryAfter:string | null}, read: () => Promise<{data:T; retryAfter:string | null}>, signal: AbortSignal) {
  let result = first
  const deadline = Date.now() + 90_000
  for (let attempts = 0; result.data.status === 'processing' && attempts < 20; attempts++) {
    const delay = retryDelay(result.retryAfter)
    if (Date.now() + delay >= deadline) break
    await new Promise<void>((resolve,reject) => {
      signal.throwIfAborted()
      const abort = () => { clearTimeout(timer); reject(signal.reason) }
      const timer = setTimeout(() => { signal.removeEventListener('abort',abort); resolve() },delay)
      signal.addEventListener('abort',abort,{once:true})
    })
    signal.throwIfAborted()
    result = await read()
  }
  return result.data
}
