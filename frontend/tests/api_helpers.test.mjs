import assert from 'node:assert/strict'
import { describe, it, beforeEach } from 'node:test'

const store = new Map()
globalThis.sessionStorage = {
  getItem: key => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => { store.set(key, String(value)) },
  removeItem: key => { store.delete(key) },
}

const {
  ApiError,
  authHeaders,
  clearApiToken,
  getApiToken,
  isInvalidClientFilename,
  isSafeExternalUrl,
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
    assert.match(statusMessage(502), /gateway error/)
    assert.equal(statusMessage(400, 'Custom backend message'), 'Custom backend message')
    const err = new ApiError('boom', 503)
    assert.equal(err.status, 503)
    assert.equal(err.name, 'ApiError')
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
