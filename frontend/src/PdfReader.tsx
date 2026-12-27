import { useEffect, useRef, useState } from 'react'
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from 'pdfjs-dist'
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { ChevronLeft, ChevronRight, Download, Maximize2, Minus, Plus } from 'lucide-react'
import { samplePdf, type DocumentRecord } from './domain'
import { IconButton } from './ui'

GlobalWorkerOptions.workerSrc = worker
export function downloadPdf(doc: DocumentRecord) {
  const url = URL.createObjectURL(doc.file ?? samplePdf(doc))
  const anchor = document.createElement('a')
  anchor.href = url; anchor.download = doc.name; anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export default function PdfReader({ doc, initialPage }: { doc: DocumentRecord; initialPage: number }) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const [page, setPage] = useState(initialPage)
  const [zoom, setZoom] = useState(1)
  const [fit, setFit] = useState<'width' | 'page'>('page')
  const [error, setError] = useState('')
  const [drawing, setDrawing] = useState(true)
  const canvas = useRef<HTMLCanvasElement>(null)
  const frame = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(560)
  useEffect(() => {
    const target = frame.current
    if (!target) return
    const ro = new ResizeObserver(entries => setWidth(entries[0].contentRect.width))
    ro.observe(target)
    return () => ro.disconnect()
  }, [])
  useEffect(() => {
    let cancelled = false
    const url = URL.createObjectURL(doc.file ?? samplePdf(doc))
    const load = getDocument({ url })
    void load.promise.then(p => { if (!cancelled) setPdf(p) }, () => { if (!cancelled) setError('This PDF could not be opened. It may be damaged or password protected.') })
    return () => { cancelled = true; void load.destroy().finally(() => URL.revokeObjectURL(url)) }
  }, [doc])
  useEffect(() => {
    if (!pdf) return
    let cancelled = false
    let task: ReturnType<Awaited<ReturnType<PDFDocumentProxy['getPage']>>['render']> | undefined
    setDrawing(true)
    void pdf.getPage(Math.max(1, Math.min(page, pdf.numPages))).then(async p => {
      const c = canvas.current
      if (!c || cancelled) return
      const base = p.getViewport({ scale: 1 })
      const available = Math.max(150, width - 32)
      const viewport = p.getViewport({ scale: Math.min(3, (fit === 'page' ? Math.min(available / base.width, 550 / base.height) : available / base.width) * zoom) })
      c.width = Math.ceil(viewport.width); c.height = Math.ceil(viewport.height)
      task = p.render({ canvas: c, viewport })
      await task.promise
      if (!cancelled) setDrawing(false)
    }).catch(() => { if (!cancelled) setError('This page could not be displayed.') })
    return () => { cancelled = true; task?.cancel() }
  }, [pdf, page, zoom, width, fit])
  return <div>
    <div className="flex flex-wrap items-center gap-1 border-b border-line px-3 py-1">
      <IconButton label="Previous PDF page" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft size={20}/></IconButton>
      <label className="font-mono text-sm"><span className="sr-only">PDF page</span><select className="min-h-11 rounded-md bg-paper px-1" value={page} onChange={e => setPage(Number(e.target.value))}>{Array.from({length: pdf?.numPages ?? Math.max(initialPage, 1)}, (_, i) => <option value={i + 1} key={i}>{i + 1}</option>)}</select> / {pdf?.numPages ?? '—'}</label>
      <IconButton label="Next PDF page" disabled={!pdf || page >= pdf.numPages} onClick={() => setPage(page + 1)}><ChevronRight size={20}/></IconButton>
      <IconButton label="Zoom out" disabled={zoom <= .5} onClick={() => setZoom(z => Math.max(.5, z - .25))}><Minus size={18}/></IconButton><IconButton label="Zoom in" disabled={zoom >= 2} onClick={() => setZoom(z => Math.min(2, z + .25))}><Plus size={18}/></IconButton>
      <IconButton label={`Fit ${fit === 'page' ? 'to width' : 'page'}`} onClick={() => { setFit(fit === 'page' ? 'width' : 'page'); setZoom(1) }}><Maximize2 size={17}/></IconButton>
      <IconButton label="Download PDF" onClick={() => downloadPdf(doc)} className="ml-auto"><Download size={18}/></IconButton>
    </div>
    <div ref={frame} className="relative max-h-[67dvh] min-h-[260px] overflow-auto bg-rail p-4">
      {error ? <p role="alert" className="p-5 text-center text-muted">{error}</p> : <>{drawing && <p role="status" className="absolute inset-x-0 top-12 text-center text-muted">Preparing PDF page…</p>}<canvas ref={canvas} aria-label={`Rendered PDF page ${page}`} className={`mx-auto bg-white shadow ${drawing ? 'invisible' : ''}`}/></>}
    </div>
  </div>
}
