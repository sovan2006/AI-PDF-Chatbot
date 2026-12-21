import { useRef, useState } from 'react'
import { AlertTriangle, BookOpen, Database, FileText, Grid2X2, Layers3, List, LoaderCircle, MessageSquare, Search, Trash2, UploadCloud, X } from 'lucide-react'
import { api, isInvalidClientFilename, type ApiState, type DocumentInfo, type Stats, type UploadResult } from './api'
import { card, field, IconButton, outline, primary } from './ui'

export function Library({ docs, stats, state, upload, open, chat, retry, remove }: {
  docs: DocumentInfo[]; stats?: Stats; state: ApiState
  upload: () => void; open: (d: DocumentInfo) => void; chat: (d: DocumentInfo) => void; retry: () => void; remove: (d: DocumentInfo) => void
}) {
  const [search, setSearch] = useState('')
  const [grid, setGrid] = useState(true)
  const shown = docs.filter(doc => doc.filename.toLowerCase().includes(search.trim().toLowerCase()))
  return <>
    <div className="flex flex-wrap items-center justify-between gap-4"><div><h1 className="text-3xl font-extrabold tracking-tight">Knowledge Base</h1><p className="mt-2 text-muted">Browse and search your indexed PDF collection.</p></div><button className={primary} onClick={upload}><UploadCloud size={17}/> Upload PDFs</button></div>
    <div className="mt-7 grid gap-3 sm:grid-cols-3">{[
      { icon: FileText, label: 'Indexed PDFs', value: stats?.documents ?? '—' },
      { icon: Layers3, label: 'Indexed chunks', value: stats?.chunks ?? '—' },
      { icon: Database, label: 'Knowledge base', value: state === 'checking' ? 'Checking…' : state === 'offline' ? 'Offline' : state === 'timeout' ? 'Timed out' : state === 'configuration_error' ? 'Not configured' : state === 'initializing' ? 'Initializing' : state === 'degraded' ? 'Degraded' : state === 'unauthorized' ? 'Locked' : stats?.documents ? 'Ready' : 'Empty' },
    ].map(({ icon: Icon, label, value }) => <div className={`${card} flex items-center gap-3 p-4`} key={label}><span className="grid size-11 shrink-0 place-items-center rounded-xl bg-soft text-link"><Icon size={19}/></span><div><div className="text-muted">{label}</div><div className="font-display text-lg font-extrabold">{value}</div></div></div>)}</div>
    <div className="mt-7 flex flex-wrap items-center gap-2"><label className={`flex flex-1 items-center gap-2 ${field}`}><Search size={18} className="shrink-0 text-muted"/><input className="min-w-0 flex-1 py-2" type="search" aria-label="Search documents" placeholder="Search documents…" value={search} onChange={e => setSearch(e.target.value)}/></label><IconButton icon={Grid2X2} label="Grid view" aria-pressed={grid} className={grid ? 'bg-soft text-link' : ''} onClick={() => setGrid(true)}/><IconButton icon={List} label="List view" aria-pressed={!grid} className={!grid ? 'bg-soft text-link' : ''} onClick={() => setGrid(false)}/></div>
    <div className={`mt-4 grid gap-3 ${grid ? 'xl:grid-cols-2' : ''}`}>{shown.map(doc => <article className={`${card} flex flex-wrap items-start gap-3 p-4`} key={doc.id}><span className="grid size-10 shrink-0 place-items-center rounded-xl bg-soft text-link"><FileText size={19}/></span><div className="min-w-0 flex-1"><h2 className="break-words font-extrabold">{doc.filename}</h2><p className="mt-1 text-muted">{[doc.pages ? `${doc.pages} pages` : '', `${doc.chunks} chunks`, doc.bytes ? `${(doc.bytes / 1024 / 1024).toFixed(2)} MiB` : ''].filter(Boolean).join(' · ')}</p><p className="mt-1 font-semibold text-good">Indexed</p></div><div className="flex flex-wrap gap-2">{doc.file_available && <button className={outline} onClick={() => open(doc)}><BookOpen size={16}/> Open PDF</button>}<button className={outline} onClick={() => chat(doc)}><MessageSquare size={16}/> Chat</button><IconButton icon={Trash2} label={`Delete ${doc.filename}`} className="hover:text-danger" onClick={() => remove(doc)}/></div></article>)}</div>
    {!shown.length && <div className={`${card} mt-2 grid justify-items-center gap-3 px-4 py-12 text-center`}><BookOpen className="text-link" size={29}/><h2 className="text-lg font-extrabold">{state === 'offline' ? 'Knowledge base is offline' : state === 'unauthorized' ? 'Access token required' : state === 'checking' ? 'Connecting to the knowledge base…' : state === 'configuration_error' ? 'API configuration is missing' : state === 'timeout' ? 'Connection timed out' : state === 'initializing' ? 'Backend is initializing' : state === 'degraded' ? 'Document service is degraded' : search ? 'No matching PDFs' : 'No indexed PDFs yet'}</h2><p className="text-muted">{state === 'offline' ? 'Connect the FastAPI service to load your indexed documents.' : state === 'unauthorized' ? 'Enter your demo access token to unlock the knowledge base.' : state === 'configuration_error' ? 'Set VITE_API_BASE_URL to the public HTTPS FastAPI origin in Netlify and rebuild the site.' : state === 'timeout' ? 'The API did not respond in time. Check the backend and retry.' : state === 'initializing' ? 'The backend is starting or waking up. Retry shortly.' : state === 'degraded' ? 'The API is reachable, but a document service is unavailable.' : search ? 'Try a different search term.' : state === 'online' ? 'Upload a PDF to start building your knowledge base.' : 'Looking up your indexed documents.'}</p>{state !== 'checking' && !search && <button className={outline} onClick={state === 'online' ? upload : retry}>{state === 'online' ? 'Upload PDFs' : state === 'unauthorized' ? 'Unlock workspace' : 'Retry connection'}</button>}</div>}
  </>
}

export function Upload({ refresh, chat, state, retry }: { refresh: () => void; chat: () => void; state: ApiState; retry: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [drag, setDrag] = useState(false)
  const [busy, setBusy] = useState(false)
  const [errors, setErrors] = useState<string[]>([])
  const [results, setResults] = useState<UploadResult[]>([])
  const unavailable = state !== 'online'
  function add(list: FileList | null) {
    if (!list || busy) return
    const issues: string[] = []
    setFiles(prev => {
      const next = [...prev]
      for (const file of Array.from(list)) {
        if (!/\.pdf$/i.test(file.name) || file.size < 1 || file.size > 25 * 1024 ** 2) issues.push(`${file.name}: choose a non-empty PDF up to 25 MiB.`)
        else if (isInvalidClientFilename(file.name)) issues.push(`${file.name}: invalid filename (avoid control characters, reserved names, or < > : " | ? *).`)
        else if (next.length >= 10) { issues.push('Select up to 10 PDFs per batch.'); break }
        else if (!next.some(f => f.name === file.name && f.size === file.size && f.lastModified === file.lastModified)) next.push(file)
      }
      return next
    })
    setErrors(issues)
  }
  async function index() {
    if (unavailable || busy || !files.length) return
    setBusy(true); setErrors([]); setResults([])
    const batch = [...files]
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort('timeout'), 300000)
    try {
      const data = await api.upload(batch, controller.signal)
      setResults(data.results)
      setFiles(batch.filter((_, index) => data.results[index]?.status === 'failed'))
      refresh()
    } catch (e) { setErrors([e instanceof Error ? e.message : 'Upload failed. Try again.']) }
    finally { clearTimeout(timeout); setBusy(false) }
  }
  return <>
    <h1 className="text-3xl font-extrabold tracking-tight">Upload Documents</h1><p className="mt-2 text-muted">Add PDFs to make them searchable in your workspace.</p>
    {unavailable && <div role="alert" className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-soft p-4">
      <div className="flex items-center gap-2 font-medium text-ink"><AlertTriangle size={18} className="shrink-0 text-warn"/><span>{state === 'unauthorized' ? 'Access token required before uploading PDFs.' : state === 'configuration_error' ? 'Production API is not configured. Set VITE_API_BASE_URL in Netlify and rebuild.' : state === 'timeout' ? 'The API request timed out. Check the backend before processing PDFs.' : state === 'degraded' ? 'The document service is degraded and cannot accept uploads.' : state === 'initializing' ? 'The backend is starting. Retry the connection before processing PDFs.' : state === 'checking' ? 'Checking the API connection before processing PDFs.' : 'Document API is offline. Start or connect the FastAPI backend before processing PDFs.'}</span></div>
      {state !== 'checking' && <button className={outline} onClick={retry}>{state === 'unauthorized' ? 'Unlock workspace' : 'Retry connection'}</button>}
    </div>}
    <div onDragOver={e => { e.preventDefault(); if (!busy && !unavailable) setDrag(true) }} onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false) }} onDrop={e => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files) }} className={`mt-7 grid justify-items-center gap-4 rounded-2xl border border-dashed p-8 text-center transition-colors sm:p-12 ${drag ? 'border-primary bg-soft' : 'border-line bg-surface'}`}>
      <div className="grid size-14 place-items-center rounded-2xl bg-soft text-link"><UploadCloud size={27}/></div><div><h2 className="text-xl font-extrabold">Drag and drop your PDFs</h2><p className="mt-2 text-muted">Up to 10 files per batch · 25 MiB per file</p></div>
      <input tabIndex={-1} aria-label="Select PDFs" type="file" accept=".pdf,application/pdf" multiple ref={input} className="sr-only" onChange={e => { add(e.target.files); e.target.value = '' }}/>
      <button className={outline} disabled={busy} onClick={() => input.current?.click()}>Browse Files</button>
    </div>
    {files.length > 0 && <section className={`${card} mt-5 p-4`}><h2 className="mb-2 text-lg font-extrabold">Selected files ({files.length})</h2>{files.map((file, i) => <div key={`${file.name}-${i}`} className="flex items-center gap-3 border-t border-line"><FileText size={18} className="shrink-0 text-link"/><span className="flex-1 break-all">{file.name}</span><IconButton icon={X} label={`Remove ${file.name}`} disabled={busy} onClick={() => setFiles(prev => prev.filter((_, index) => index !== i))}/></div>)}<button className={`${primary} mt-3`} disabled={busy || unavailable} onClick={() => void index()}>{busy && <LoaderCircle className="animate-spin" size={16}/>} {busy ? 'Indexing PDFs…' : 'Process PDFs'}</button>{busy && <p className="mt-2 text-muted" role="status">Extracting text and updating the knowledge base. This can take a moment.</p>}</section>}
    {errors.length > 0 && <ul className="mt-4 space-y-2 text-danger" role="alert">{errors.map((error, i) => <li key={i}>{error}</li>)}</ul>}
    {results.length > 0 && <section className={`${card} mt-5 p-4`} aria-live="polite"><h2 className="mb-2 text-lg font-extrabold">Processing results</h2>{results.map((r, i) => <div className="border-t border-line py-3" key={i}><p className="break-all font-semibold">{r.filename}</p><p className={r.status === 'failed' ? 'text-danger' : r.status === 'indexed' ? 'text-good' : 'text-muted'}>{r.status === 'indexed' ? `Indexed successfully · ${r.pages} pages · ${r.chunks} chunks · ${r.embeddings} embeddings` : r.message || (r.status === 'duplicate' ? 'Already indexed' : 'Processing failed')}</p>{r.warning && <p className="mt-1 text-warn">{r.warning}</p>}</div>)}{results.some(r => r.status === 'indexed' || r.status === 'duplicate') && <button className={primary} onClick={chat}><MessageSquare size={16}/> Go to AI Workspace</button>}</section>}
  </>
}
