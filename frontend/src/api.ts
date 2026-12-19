export type DocumentInfo = { id: string; filename: string; pages: number | null; chunks: number; bytes: number | null; file_available: boolean }
export type Stats = { documents: number; chunks: number; embedding_model: string }
export type Source = { rank: number; file: string; page: number | null; chunk_index: number | null; document_id?: string; similarity_score?: number; hybrid_score?: number }
export type Answer = { answer: string; sources: Source[] }
export type UploadResult = { filename: string; status: 'indexed' | 'duplicate' | 'failed'; pages?: number; chunks?: number; embeddings?: number; message?: string }

const base = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${base}/api${path}`, { credentials: 'include', ...init })
  } catch {
    throw new Error('Cannot reach the document service. Check your API connection and try again.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) throw new Error(typeof data?.detail === 'string' ? data.detail : 'The document service is unavailable. Check your API connection and try again.')
  return data
}

export const api = {
  documents: (signal?: AbortSignal) => request<DocumentInfo[]>('/documents', { signal }),
  stats: (signal?: AbortSignal) => request<Stats>('/knowledge-base/stats', { signal }),
  chat: (question: string, scope: string, topK: number) => request<Answer>('/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, document_id: scope || null, top_k: topK }),
  }),
  upload: (files: File[]) => {
    const body = new FormData()
    files.forEach(file => body.append('files', file))
    return request<{ results: UploadResult[] }>('/documents/upload', { method: 'POST', body })
  },
  pdf: (id: string, download = false) => `${base}/api/documents/${encodeURIComponent(id)}/file${download ? '?download=true' : ''}`,
}
