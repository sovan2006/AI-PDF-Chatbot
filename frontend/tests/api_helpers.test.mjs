import assert from 'node:assert/strict'
import { describe, it, beforeEach } from 'node:test'

const store = new Map()
globalThis.sessionStorage = {
  getItem: key => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => { store.set(key, String(value)) },
  removeItem: key => { store.delete(key) },
}

const {
  api,
  ApiError,
  authHeaders,
  clearApiToken,
  getApiToken,
  isInvalidClientFilename,
  isSafeExternalUrl,
  normalizeApiBase,
  setApiToken,
  statusMessage,
} = await import('../src/api.ts')

describe('frontend api helpers', () => {
  beforeEach(() => store.clear())

  it('manages sessionStorage API token safely', () => {
    assert.equal(getApiToken(), '')
    assert.deepEqual(authHeaders(), {})
    setApiToken('  demo-pass  ')
    assert.equal(getApiToken(), 'demo-pass')
    assert.deepEqual(authHeaders(), { Authorization: 'Bearer demo-pass' })
    clearApiToken()
    assert.equal(getApiToken(), '')
  })

  it('maps HTTP status codes to clear user messages', () => {
    assert.match(statusMessage(401), /Access token required/)
    assert.match(statusMessage(404), /VITE_API_BASE_URL/)
    assert.match(statusMessage(413), /payload limit/)
    assert.match(statusMessage(429), /Too many requests/)
    assert.match(statusMessage(502), /Backend unavailable/)
    assert.match(statusMessage(503), /Backend unavailable/)
    assert.match(statusMessage(504), /Backend unavailable/)
    assert.match(statusMessage(403), /not permitted/)
    assert.match(statusMessage(400), /not accepted/)
    assert.match(statusMessage(422), /not accepted/)
    assert.match(statusMessage(500), /internal error/)
    assert.equal(statusMessage(400, 'Custom backend message'), 'Custom backend message')
    const err = new ApiError('boom', 503)
    assert.equal(err.status, 503)
    assert.equal(err.name, 'ApiError')
  })

  it('accepts only backend origins and requires HTTPS for production', () => {
    assert.equal(normalizeApiBase('https://api.example.com/'), 'https://api.example.com')
    assert.equal(normalizeApiBase(''), '')
    assert.throws(() => normalizeApiBase('https://api.example.com/api'), /origin only/)
    assert.throws(() => normalizeApiBase('http://api.example.com', true), /public HTTPS/)
    assert.throws(() => normalizeApiBase('https://user:pass@api.example.com'), /origin only/)
  })

  it('uses the health endpoint and retries transient safe GET requests', async () => {
    const previousFetch = globalThis.fetch
    const requests = []
    globalThis.fetch = async (url, init) => {
      requests.push({ url, method: init.method })
      return requests.length === 1
        ? Response.json({ detail: 'starting' }, { status: 503 })
        : Response.json({ status: 'online' })
    }
    try {
      assert.deepEqual(await api.health(), { status: 'online' })
      assert.deepEqual(requests, [
        { url: '/api/health', method: undefined },
        { url: '/api/health', method: undefined },
      ])
    } finally {
      globalThis.fetch = previousFetch
    }
  })

  it('treats a 503 readiness response as a degraded service, not a transport failure', async () => {
    const previousFetch = globalThis.fetch
    globalThis.fetch = async () => Response.json(
      { status: 'degraded', checks: { llm_key_configured: false } },
      { status: 503 },
    )
    try {
      assert.deepEqual(await api.readiness(), {
        status: 'degraded',
        checks: { llm_key_configured: false },
      })
    } finally {
      globalThis.fetch = previousFetch
    }
  })

  it('does not retry non-idempotent chat requests', async () => {
    const previousFetch = globalThis.fetch
    let attempts = 0
    globalThis.fetch = async () => {
      attempts++
      return Response.json({ detail: 'service unavailable' }, { status: 503 })
    }
    try {
      await assert.rejects(api.chat('question', '', 5), error => error instanceof ApiError && error.status === 503)
      assert.equal(attempts, 1)
    } finally {
      globalThis.fetch = previousFetch
    }
  })

  it('validates external markdown URLs strictly', () => {
    assert.equal(isSafeExternalUrl('https://example.com/docs'), true)
    assert.equal(isSafeExternalUrl('http://127.0.0.1:8000/docs'), true)
    assert.equal(isSafeExternalUrl('mailto:test@example.com'), true)
    assert.equal(isSafeExternalUrl('javascript:alert(1)'), false)
    assert.equal(isSafeExternalUrl('data:text/html,<script>alert(1)</script>'), false)
    assert.equal(isSafeExternalUrl(''), false)
    assert.equal(isSafeExternalUrl(undefined), false)
  })

  it('matches backend filename validation rules', () => {
    assert.equal(isInvalidClientFilename('research_transformer.pdf'), false)
    assert.equal(isInvalidClientFilename('unicode_café_résumé.pdf'), false)
    assert.equal(isInvalidClientFilename('special_a#b&c(1) [test].pdf'), false)
    assert.equal(isInvalidClientFilename('<img src=x onerror=alert(1)>.pdf'), true)
    assert.equal(isInvalidClientFilename('CON.pdf'), true)
    assert.equal(isInvalidClientFilename('bad\nname.pdf'), true)
    assert.equal(isInvalidClientFilename('notes.txt'), true)
    assert.equal(isInvalidClientFilename('a'.repeat(197) + '.pdf'), true)
  })
})
