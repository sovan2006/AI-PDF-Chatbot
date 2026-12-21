import { useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ChevronLeft, ChevronRight, Expand, LoaderCircle, Minus, Plus, Scan, Search, Shrink, X } from 'lucide-react'
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { api, authHeaders, type DocumentInfo } from './api'
import { field, IconButton, outline } from './ui'

GlobalWorkerOptions.workerSrc = workerUrl

function CanvasPage({ pdf, page, width }: { pdf: PDFDocumentProxy; page: number; width: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    let active = true
    let render: { cancel: () => void } | undefined
    setError(false)
    const canvas = ref.current
    if (!canvas) return
    pdf.getPage(page).then(async item => {
      if (!active) return
      const scale = width / item.getViewport({ scale: 1 }).width
      const viewport = item.getViewport({ scale })
      const density = Math.min(2, window.devicePixelRatio || 1)
      canvas.width = Math.floor(viewport.width * density)
      canvas.height = Math.floor(viewport.height * density)
      canvas.style.width = `${viewport.width}px`
      canvas.style.height = `${viewport.height}px`
      const job = item.render({ canvas, viewport, transform: [density, 0, 0, density, 0, 0] })
      render = job
      await job.promise
    }).catch(() => { if (active) setError(true) })
    return () => { active = false; render?.cancel() }
  }, [pdf, page, width])
  return <>{error && <p className="p-3 text-danger">Page {page} could not be rendered.</p>}<canvas className={error ? 'hidden' : 'block bg-white shadow-sm'} ref={ref} role="img" aria-label={`PDF page ${page}`}/></>
}

export default function Reader({ document, initialPage, close }: { document: DocumentInfo; initialPage: number; close: () => void }) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const [page, setPage] = useState(initialPage)
  const [pageText, setPageText] = useState(String(initialPage))
  const [zoom, setZoom] = useState(1)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [matches, setMatches] = useState<number[] | null>([])
  const [searchError, setSearchError] = useState(false)
  const [full, setFull] = useState(false)
  const [width, setWidth] = useState(270)
  const host = useRef<HTMLDivElement>(null)
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let current = true
    const task = getDocument({ url: api.pdf(document.id), httpHeaders: authHeaders() })
    task.promise.then(value => {
      if (!current) return
      setPdf(value)
      const target = Math.max(1, Math.min(initialPage, value.numPages))
      setPage(target); setPageText(String(target))
    }).catch((err: unknown) => {
      if (!current) return
      const status = typeof err === 'object' && err !== null && 'status' in err ? Number((err as { status?: unknown }).status) : undefined
      if (status === 401) setError('Access token required or expired. Unlock the workspace to view this PDF.')
      else if (status === 404) setError('The original PDF is no longer available on the server.')
      else setError('The original PDF could not be loaded.')
    })
    return () => { current = false; void task.destroy().catch(() => {}) }
  }, [document.id, initialPage])
  useEffect(() => {
    if (!host.current) return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(160, Math.floor(entry.contentRect.width) - 26)))
    observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  useEffect(() => {
    if (!pdf || !search) return
    let active = true
    setMatches(null); setSearchError(false)
    void (async () => {
      const found: number[] = []
      for (let p = 1; p <= pdf.numPages && active; p++) {
        const contents = await (await pdf.getPage(p)).getTextContent()
        const text = contents.items.map(item => 'str' in item ? item.str : '').join(' ').replace(/\s+/g, ' ').toLowerCase()
        if (text.includes(search.toLowerCase())) found.push(p)
      }
      if (active) setMatches(found)
    })().catch(() => { if (active) { setMatches([]); setSearchError(true) } })
    return () => { active = false }
  }, [pdf, search])
  useEffect(() => {
    const el = top.current
    const change = () => setFull(window.document.fullscreenElement === el)
    window.document.addEventListener('fullscreenchange', change)
    return () => window.document.removeEventListener('fullscreenchange', change)
  }, [])
  function go(target: number) {
    if (!pdf) return
    const next = Number.isFinite(target) && target >= 1 ? Math.min(pdf.numPages, Math.floor(target)) : page
    setPage(next); setPageText(String(next)); host.current?.scrollTo(0, 0)
  }
  function commitPageInput() {
    const trimmed = pageText.trim()
    if (!trimmed) { setPageText(String(page)); return }
    go(Number(trimmed))
  }
  const thumbs = pdf ? Array.from({ length: Math.min(pdf.numPages, 5) }, (_, i) => i + Math.max(1, Math.min(page - 2, pdf.numPages - 4))) : []
  return <div ref={top} className="flex h-full min-h-0 flex-col bg-surface">
    <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2"><h2 className="truncate px-1 font-extrabold" title={document.filename}>{document.filename}</h2><IconButton icon={X} label="Close PDF reader" onClick={close}/></div>
    {pdf && <div className="space-y-2 border-b border-line p-2">
      <div className="flex flex-wrap items-center justify-center">
        <IconButton icon={ChevronLeft} label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}/>
        <form onSubmit={e => { e.preventDefault(); commitPageInput() }} className="flex items-center gap-1 text-muted"><input aria-label="Page number" className={`${field} w-13 px-1 text-center`} inputMode="numeric" value={pageText} onChange={e => setPageText(e.target.value)} onBlur={commitPageInput}/> / {pdf.numPages}</form>
        <IconButton icon={ChevronRight} label="Next page" disabled={page >= pdf.numPages} onClick={() => go(page + 1)}/>
        <IconButton icon={Minus} label="Zoom out" disabled={zoom <= .5} onClick={() => setZoom(z => Math.max(.5, z - .25))}/>
        <IconButton icon={Plus} label="Zoom in" disabled={zoom >= 3} onClick={() => setZoom(z => Math.min(3, z + .25))}/>
        <IconButton icon={Scan} label="Fit to width" onClick={() => setZoom(1)}/>
        {window.document.fullscreenEnabled && <IconButton icon={full ? Shrink : Expand} label={full ? 'Exit fullscreen' : 'Fullscreen reader'} onClick={() => { void (full ? window.document.exitFullscreen() : top.current?.requestFullscreen())?.catch(() => setError('Fullscreen is unavailable in this browser.')) }}/>}
        <IconButton icon={ArrowDownToLine} label="Download original PDF" onClick={() => { void api.downloadPdf(document.id, document.filename).catch(e => setError(e instanceof Error ? e.message : 'Download failed.')) }}/>
      </div>
      <form className="flex gap-1" onSubmit={e => { e.preventDefault(); setSearch(query.trim().replace(/\s+/g, ' ')) }}><input className={`${field} w-0 flex-1`} type="search" aria-label="Search PDF text" placeholder="Find text in PDF" value={query} onChange={e => { setQuery(e.target.value); if (!e.target.value) setSearch('') }}/><IconButton icon={Search} type="submit" label="Find text"/></form>
      {search && <div className="flex flex-wrap items-center gap-1 text-muted" role="status">{matches === null ? 'Searching…' : searchError ? 'PDF text could not be searched.' : !matches.length ? 'No matching text.' : matches.map(p => <button className={outline} key={p} onClick={() => go(p)}>Page {p}</button>)}</div>}
      <div className="flex justify-center gap-1" aria-label="Page thumbnails">{thumbs.map(p => <button key={p} onClick={() => go(p)} aria-label={`Go to page ${p}`} aria-current={p === page ? 'page' : undefined} className={`grid min-h-11 min-w-11 justify-items-center rounded-md border p-1 text-xs text-muted ${p === page ? 'border-primary bg-soft' : 'border-line hover:bg-soft'}`}><CanvasPage pdf={pdf} page={p} width={33}/>{p}</button>)}</div>
    </div>}
    <div className="min-h-0 flex-1 overflow-auto bg-canvas p-3" ref={host}>
      {error && <p className="p-3 text-danger" role="alert">{error}</p>}
      {!pdf && !error && <p className="flex items-center gap-2 p-3 text-muted" role="status"><LoaderCircle className="animate-spin" size={17}/> Loading PDF…</p>}
      {pdf && <div className="mx-auto w-max"><CanvasPage pdf={pdf} page={page} width={width * zoom}/></div>}
    </div>
  </div>
}
