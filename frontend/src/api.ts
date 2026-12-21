export type DocumentInfo = { id: string; filename: string; pages: number | null; chunks: number; bytes: number | null; file_available: boolean }
export type Stats = { documents: number; chunks: number; embedding_model: string }
export type Source = { rank: number; file: string; page: number | null; chunk_index: number | null; document_id?: string; similarity_score?: number; hybrid_score?: number }
export type Answer = { answer: string; sources: Source[] }
export type UploadResult = { filename: string; status: 'indexed' | 'duplicate' | 'failed'; pages?: number; chunks?: number; embeddings?: number; message?: string; warning?: string }
export type Readiness = { status: 'ready' | 'degraded'; checks: Record<string, boolean> }
export type ApiState = 'checking' | 'online' | 'offline' | 'unauthorized' | 'initializing' | 'degraded' | 'timeout' | 'configuration_error'

const tokenKey = 'documind-api-token-v1'
const production = Boolean(import.meta.env?.PROD)
const rawBase = import.meta.env?.VITE_API_BASE_URL?.trim() || ''

export function normalizeApiBase(value: string, isProduction = false): string {
  const configured = value.trim()
  if (!configured) return ''

  let url: URL
  try {
    url = new URL(configured)
  } catch {
    throw new Error('VITE_API_BASE_URL must be an absolute backend URL, such as https://api.example.com.')
  }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname !== '/') {
    throw new Error('VITE_API_BASE_URL must be an HTTP(S) origin only, without credentials, a path, query, or fragment.')
  }
  if (isProduction && (url.protocol !== 'https:' || /^(localhost|127(?:\.\d{1,3}){3}|\[::1\])$/i.test(url.hostname))) {
    throw new Error('Production VITE_API_BASE_URL must use a public HTTPS backend origin.')
  }
  return url.origin
}

let base = ''
let configurationError = ''
try {
  base = normalizeApiBase(rawBase, production)
  if (production && !base) {
    configurationError = 'Production API is not configured. Set VITE_API_BASE_URL to the public HTTPS FastAPI origin in Netlify, then rebuild.'
  }
} catch (error) {
  configurationError = error instanceof Error ? error.message : 'VITE_API_BASE_URL is invalid.'
}

export class ApiError extends Error {
  status?: number
  kind: 'http' | 'network' | 'timeout' | 'configuration' | 'cancelled'
  constructor(message: string, status?: number, kind: ApiError['kind'] = 'http') {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.kind = kind
  }
}

export function isSafeExternalUrl(href?: string): boolean {
  if (!href) return false
  try {
    const parsed = new URL(href)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' || parsed.protocol === 'mailto:'
  } catch {
    return false
  }
}

export function isInvalidClientFilename(name: string): boolean {
  if (!name || name.length > 200 || !/\.pdf$/i.test(name)) return true
  if (/[\x00-\x1f\x7f<>:"|?*]/.test(name)) return true
  const stem = name.replace(/\.pdf$/i, '').trim().toUpperCase()
  return /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$/.test(stem)
}

export function getApiToken(): string {
  try { return sessionStorage.getItem(tokenKey) || '' } catch { return '' }
}
export function setApiToken(token: string): void {
  try {
    if (token.trim()) sessionStorage.setItem(tokenKey, token.trim())
    else sessionStorage.removeItem(tokenKey)
  } catch { /* sessionStorage may be unavailable */ }
}
export function clearApiToken(): void {
  try { sessionStorage.removeItem(tokenKey) } catch { /* ignore */ }
}

export function authHeaders(): Record<string, string> {
  const token = getApiToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export function statusMessage(status: number, detail?: string): string {
  if (detail) return detail
  if (status === 401) return 'Access token required. Unlock the workspace with your passphrase.'
  if (status === 404) return 'API endpoint not found (HTTP 404). Verify VITE_API_BASE_URL and the backend route.'
  if (status === 413) return 'Upload rejected (HTTP 413): file exceeds server payload limit.'
  if (status === 429) return 'Too many requests (HTTP 429). Wait a moment and try again.'
  if (status === 403) return 'This account is not permitted to access the requested resource.'
  if (status === 502 || status === 503 || status === 504) return `Backend unavailable (HTTP ${status}). The API may be starting, restarting, or timed out.`
  if (status === 500) return 'The document service encountered an internal error. Try again shortly.'
  if (status === 400 || status === 422) return 'The request was not accepted. Check the submitted information and try again.'
  return `The document service returned an error (HTTP ${status}). Check your API connection and try again.`
}

async function fetchOnce(url: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  const controller = new AbortController()
  const parentSignal = init.signal
  let didTimeout = false
  const onParentAbort = () => controller.abort(parentSignal?.reason)
  if (parentSignal?.aborted) onParentAbort()
  else parentSignal?.addEventListener('abort', onParentAbort, { once: true })
  const timer = setTimeout(() => {
    didTimeout = true
    controller.abort()
  }, timeoutMs)
  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } catch {
    if (parentSignal?.aborted) {
      const timedOut = parentSignal.reason === 'timeout'
      throw new ApiError(
        timedOut ? 'The request timed out. Check your API connection and try again.' : 'The request was cancelled.',
        undefined,
        timedOut ? 'timeout' : 'cancelled',
      )
    }
    if (didTimeout) throw new ApiError('The request timed out. Check your API connection and try again.', undefined, 'timeout')
    throw new ApiError('Cannot reach the document service. Check the backend URL, DNS, and CORS configuration.', undefined, 'network')
  } finally {
    clearTimeout(timer)
    parentSignal?.removeEventListener('abort', onParentAbort)
  }
}

async function fetchApi(path: string, init: RequestInit = {}): Promise<Response> {
  if (configurationError) throw new ApiError(configurationError, undefined, 'configuration')
  const method = (init.method || 'GET').toUpperCase()
  const retrySafe = method === 'GET'
  const timeoutMs = method === 'POST' ? (path === '/chat' ? 60000 : 300000) : 15000
  const maxRetries = retrySafe ? 2 : 0
  const url = `${base}/api${path}`
  const headers = new Headers(authHeaders())
  new Headers(init.headers).forEach((value, key) => headers.set(key, value))

  for (let attempt = 0; ; attempt++) {
    let response: Response
    try {
      response = await fetchOnce(url, { ...init, headers }, timeoutMs)
    } catch (error) {
      if (retrySafe && attempt < maxRetries && error instanceof ApiError && ['network', 'timeout'].includes(error.kind)) {
        await new Promise(resolve => setTimeout(resolve, 250 * 2 ** attempt))
        continue
      }
      throw error
    }
    const transientStatus = response.status === 502 || response.status === 504 || (response.status === 503 && path !== '/ready')
    if (retrySafe && attempt < maxRetries && transientStatus) {
      await response.body?.cancel()
      await new Promise(resolve => setTimeout(resolve, 250 * 2 ** attempt))
      continue
    }
    return response
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetchApi(path, init)
  const contentType = response.headers.get('content-type') || ''
  const isJson = contentType.includes('json')
  const data = isJson ? await response.json().catch(() => null) : null
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : undefined
    throw new ApiError(statusMessage(response.status, detail), response.status)
  }
  if (!isJson || data === null) {
    throw new ApiError('API returned non-JSON content (possible SPA fallback misconfiguration). Check VITE_API_BASE_URL and backend routing.', response.status)
  }
  return data as T
}

async function readiness(signal?: AbortSignal): Promise<Readiness> {
  const response = await fetchApi('/ready', { signal })
  const contentType = response.headers.get('content-type') || ''
  const data = contentType.includes('json') ? await response.json().catch(() => null) : null
  if ((!response.ok && response.status !== 503) || !data || !['ready', 'degraded'].includes(data.status)) {
    const detail = typeof data?.detail === 'string' ? data.detail : undefined
    throw new ApiError(statusMessage(response.status, detail), response.status)
  }
  return data as Readiness
}

export const api = {
  base,
  configurationError,
  health: (signal?: AbortSignal) => request<{ status: string }>('/health', { signal }),
  readiness,
  documents: (signal?: AbortSignal) => request<DocumentInfo[]>('/documents', { signal }),
  stats: (signal?: AbortSignal) => request<Stats>('/knowledge-base/stats', { signal }),
  verifyAuth: (token?: string, signal?: AbortSignal) => {
    const headers = token !== undefined ? (token.trim() ? { Authorization: `Bearer ${token.trim()}` } : undefined) : undefined
    return request<{ authenticated: boolean; auth_enabled: boolean }>('/auth/verify', { signal, headers })
  },
  deleteDocument: (id: string) => request<{ deleted: string; filename: string; chunks_removed: number }>(`/documents/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  chat: (question: string, scope: string, topK: number, signal?: AbortSignal) => request<Answer>('/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, document_id: scope || null, top_k: topK }),
    signal,
  }),
  upload: (files: File[], signal?: AbortSignal) => {
    const body = new FormData()
    files.forEach(file => body.append('files', file))
    return request<{ results: UploadResult[] }>('/documents/upload', { method: 'POST', body, signal })
  },
  pdf: (id: string, download = false) => `${base}/api/documents/${encodeURIComponent(id)}/file${download ? '?download=true' : ''}`,
  downloadPdf: async (id: string, filename: string) => {
    const res = await fetchApi(`/documents/${encodeURIComponent(id)}/file?download=true`)
    if (!res.ok) {
      const contentType = res.headers.get('content-type') || ''
      const data = contentType.includes('json') ? await res.json().catch(() => null) : null
      const detail = typeof data?.detail === 'string' ? data.detail : undefined
      throw new ApiError(statusMessage(res.status, detail), res.status)
    }
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
}
