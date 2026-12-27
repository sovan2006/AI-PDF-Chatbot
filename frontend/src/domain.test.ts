import { describe, expect, it } from 'vitest'
import { makeTurnInput, conversationPath, retryDelay } from './api'
import { citations, demoDocuments, pageContent, resolveDemo, samplePdf, validatePdf } from './domain'

describe('document preview', () => {
  it('rejects unsupported, empty and oversized files', () => {
    expect(validatePdf({name:'notes.docx',type:'',size:100})).toMatch(/PDF/)
    expect(validatePdf({name:'notes.pdf',type:'application/pdf',size:0})).toMatch(/empty/)
    expect(validatePdf({name:'notes.pdf',type:'application/pdf',size:26 * 1024 * 1024})).toMatch(/25 MB/)
  })
  it('puts exact evidence on the cited pages', async () => {
    for (const citation of citations) expect(pageContent(demoDocuments[0],citation.page).text).toBe(citation.quote)
    const content = await samplePdf(demoDocuments[0]).text()
    expect(content).toMatch(/^%PDF/)
    expect(content).toContain('/Count 12')
    expect(content).toContain('Unsupervised learning works with unlabeled data')
  })
})
describe('turn contract', () => {
  it('rejects empty and overlong input and preserves the logical retry ID', () => {
    expect(() => makeTurnInput('  ','en',[])).toThrow()
    expect(() => makeTurnInput('a'.repeat(4001),'en',[])).toThrow()
    const first = makeTurnInput('Question','hi',[])
    expect(makeTurnInput('Question','hi',[],first.client_request_id).client_request_id).toBe(first.client_request_id)
    expect(first.document_ids).toBeUndefined()
  })
  it('maps only supported paths and respects Retry-After', () => {
    expect(conversationPath('workspace','conversation',true,'turn')).toBe('/workspaces/workspace/conversations/conversation/turns/turn')
    expect(retryDelay('12')).toBe(12000)
  })
  it('returns evidence only within the sample collection and the selected scope', () => {
    const turn = {id:'turn',question:'Explain supervised learning',status:'processing',citations:[]} as const
    expect(resolveDemo({...turn,citations:[],scope:['ml']}).citations).toEqual(citations)
    expect(resolveDemo({...turn,citations:[],scope:['rm']}).status).toBe('insufficient_evidence')
  })
})
