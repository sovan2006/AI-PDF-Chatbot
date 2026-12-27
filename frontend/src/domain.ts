export type DocumentRecord = { id: string; name: string; size: string; uploaded: string; pages?: number; file?: File }
export type Citation = { id: number; page: number; heading: string; quote: string; documentId: string }
export type Language = 'auto' | 'en' | 'bn' | 'hi'
export type Turn = { id: string; question: string; status: 'processing' | 'answered' | 'insufficient_evidence' | 'failed' | 'redacted'; citations: Citation[]; answer?: string; scope?: string[]; language?: Language }
export type Conversation = { id: string; title: string; turns: Turn[]; created: string; updated: string }

export const citations: Citation[] = [
  { id: 1, page: 4, heading: 'Supervised learning', quote: 'Supervised learning uses labeled examples to learn a mapping from inputs to known outputs. The resulting model can predict labels or values for new observations.', documentId: 'ml' },
  { id: 2, page: 7, heading: 'Unsupervised learning', quote: 'Unsupervised learning works with unlabeled data, aiming to discover hidden patterns, groupings, or structure within the dataset.', documentId: 'ml' },
]
const dateAgo = (days: number) => new Date(Date.now() - days * 86400000).toISOString()
export const demoDocuments: DocumentRecord[] = [
  { id: 'ml', name: 'Machine Learning Foundations.pdf', size: 'Sample PDF', uploaded: dateAgo(0), pages: 12 },
  { id: 'rm', name: 'Research Methodology.pdf', size: 'Sample PDF', uploaded: dateAgo(1), pages: 1 },
  { id: 'nn', name: 'Neural Networks Notes.pdf', size: 'Sample PDF', uploaded: dateAgo(2), pages: 1 },
  { id: 'fr', name: 'Financial Report Sample.pdf', size: 'Sample PDF', uploaded: dateAgo(3), pages: 1 },
]
export const sampleTurn: Turn = { id: 'example', status: 'answered', question: 'What is the difference between supervised and unsupervised learning?', citations }
export const demoConversations: Conversation[] = [
  { id: 'learning', title: 'Learning paradigms', turns: [sampleTurn], created: dateAgo(0), updated: dateAgo(0) },
  { id: 'methods', title: 'Research methods overview', turns: [], created: dateAgo(0), updated: dateAgo(0) },
  { id: 'networks', title: 'Neural network architecture', turns: [], created: dateAgo(1), updated: dateAgo(1) },
  { id: 'finance', title: 'Financial report summary', turns: [], created: dateAgo(2), updated: dateAgo(2) },
]
export const statusCopy = {
  processing: 'Searching your documents and preparing an evidence-grounded answer.',
  insufficient_evidence: 'I couldn’t find enough supporting evidence in your selected documents.',
  failed: 'DocuMind couldn’t complete this request. You can retry it.',
  redacted: 'This answer is no longer available because its supporting document evidence has changed or become unavailable.',
}

export function validatePdf(file: Pick<File, 'name' | 'type' | 'size'>) {
  if (!/\.pdf$/i.test(file.name) || (file.type && file.type !== 'application/pdf')) return 'Choose a PDF file.'
  if (file.size === 0) return 'This PDF is empty.'
  if (file.size > 25 * 1024 * 1024) return 'The local preview limit is 25 MB.'
  return ''
}

export function resolveDemo(turn: Turn): Turn {
  if ((!turn.scope?.length || turn.scope.includes('ml')) && /\b(supervised|unsupervised|learning paradigms)\b/i.test(turn.question)) {
    const answer = turn.language === 'bn' ? 'সুপারভাইজড লার্নিং লেবেলযুক্ত উদাহরণ থেকে শেখে [1]। আনসুপারভাইজড লার্নিং লেবেলবিহীন ডেটায় গঠন ও প্যাটার্ন খুঁজে পায় [2]।' : turn.language === 'hi' ? 'सुपरवाइज़्ड लर्निंग लेबल वाले उदाहरणों से सीखती है [1]। अनसुपरवाइज़्ड लर्निंग बिना लेबल वाले डेटा में पैटर्न और संरचना खोजती है [2]।' : undefined
    return { ...turn, status: 'answered', citations, answer }
  }
  return { ...turn, status: 'insufficient_evidence', citations: [] }
}

export function pageContent(doc: DocumentRecord, page: number) {
  const source = citations.find(item => item.documentId === doc.id && item.page === page)
  if (source) return { title: source.heading, text: source.quote, sub: source.id === 1 ? 'Labels and prediction' : 'Patterns and structure', detail: source.id === 1 ? 'A classification model predicts a category, while a regression model predicts a numeric value.' : 'Clustering groups related observations. Dimensionality reduction represents data using fewer variables.' }
  return { title: page === 1 ? doc.name.replace(/\.pdf$/i, '') : 'Study notes', text: 'This page belongs to a synthetic document prepared for the DocuMind design preview.', sub: 'About this sample', detail: 'These examples are not connected to a live workspace.' }
}

export function samplePdf(doc: DocumentRecord) {
  const pages = doc.pages ?? 1
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', `<< /Type /Pages /Count ${pages} /Kids [${Array.from({ length: pages }, (_, i) => `${4 + i * 2} 0 R`).join(' ')}] >>`, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
  const escape = (s: string) => s.replace(/[\\()]/g, '\\$&')
  for (let i = 1; i <= pages; i++) {
    const content = pageContent(doc, i)
    const wrap = (text: string) => text.match(/.{1,69}(?:\s|$)/g)?.map(line => line.trim()) ?? []
    const lines = [...wrap(content.text), '', content.sub, ...wrap(content.detail)]
    const stream = `BT /F1 10 Tf 54 740 Td (${escape(doc.name)}) Tj 0 -60 Td /F1 22 Tf (${escape(content.title)}) Tj 0 -36 Td /F1 13 Tf 23 TL ${lines.map((line, k) => `${k ? 'T* ' : ''}(${escape(line)}) Tj`).join('\n')} ET\nBT /F1 10 Tf 54 50 Td (Page ${i} of ${pages}) Tj ET`
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${3 + i * 2} 0 R >>`, `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`)
  }
  let text = '%PDF-1.4\n'
  const offsets = objects.map((object, i) => { const offset = text.length; text += `${i + 1} 0 obj\n${object}\nendobj\n`; return offset })
  const xref = text.length
  text += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.map(o => `${String(o).padStart(10, '0')} 00000 n \n`).join('')}trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`
  return new Blob([text], { type: 'application/pdf' })
}
