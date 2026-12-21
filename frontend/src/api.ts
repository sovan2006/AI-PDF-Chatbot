export type DocumentInfo = { id: string; filename: string; pages: number | null; chunks: number; bytes: number | null; file_available: boolean }
export type Stats = { documents: number; chunks: number; embedding_model: string }
export type Source = { rank: number; file: string; page: number | null; chunk_index: number | null; document_id?: string; similarity_score?: number; hybrid_score?: number }
export type Answer = { answer: string; sources: Source[] }
export type UploadResult = { filename: string; status: 'indexed' | 'duplicate' | 'failed'; pages?: number; chunks?: number; embeddings?: number; message?: string; warning?: string }

const tokenKey = 'documind-api-token-v1'
const base = (import.meta.env?.VITE_API_BASE_URL || '').replace(/\/+$/, '')

export class ApiError extends Error {
  status?: number
  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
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
  if (status === 404) return 'API endpoint not found (HTTP 404). Verify VITE_API_BASE_URL or the /api proxy.'
  if (status === 413) return 'Upload rejected (HTTP 413): file exceeds server payload limit.'
  if (status === 429) return 'Too many requests (HTTP 429). Wait a moment and try again.'
  if (status === 502 || status === 504) return `Backend gateway error (HTTP ${status}). The API may be restarting or timed out.`
  return `The document service returned an error (HTTP ${status}). Check your API connection and try again.`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    const mergedHeaders = { ...authHeaders(), ...(init?.headers as Record<string, string> | undefined) }
    response = await fetch(`${base}/api${path}`, { ...init, headers: mergedHeaders })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError('The request timed out or was cancelled. Check your API connection and try again.')
    }
    throw new ApiError('Cannot reach the document service. Check your API connection and try again.')
  }
  const contentType = response.headers.get('content-type') || ''
  const isJson = contentType.includes('application/json')
  const data = isJson ? await response.json().catch(() => null) : null
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : undefined
    throw new ApiError(statusMessage(response.status, detail), response.status)
  }
  if (!isJson || data === null) {
    throw new ApiError('API returned non-JSON content (possible SPA fallback misconfiguration). Check VITE_API_BASE_URL or /api proxy.', response.status)
  }
  return data as T
}

export const api = {
  base,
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
    let res: Response
    try {
      res = await fetch(`${base}/api/documents/${encodeURIComponent(id)}/file?download=true`, { headers: authHeaders() })
    } catch {
      throw new ApiError('Cannot reach the document service. Check your API connection and try again.')
    }
    if (!res.ok) {
      const contentType = res.headers.get('content-type') || ''
      const data = contentType.includes('application/json') ? await res.json().catch(() => null) : null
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
