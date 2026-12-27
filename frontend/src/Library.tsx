import { useRef, useState } from 'react'
import { ArrowDownUp, ArrowUpRight, FileText, LayoutGrid, List, MessageSquarePlus, Search, Trash2, UploadCloud } from 'lucide-react'
import { validatePdf, type DocumentRecord } from './domain'
import { FileIcon, IconButton, field, outline, primary } from './ui'

export function Library({ docs, open, ask, remove, upload }: { docs: DocumentRecord[]; open: (doc: DocumentRecord) => void; ask: (doc: DocumentRecord) => void; remove: (doc: DocumentRecord) => void; upload: () => void }) {
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState('recent')
  const [filter, setFilter] = useState('all')
  const [grid, setGrid] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const list = docs.filter(d => d.name.toLowerCase().includes(query.toLowerCase()) && (filter === 'all' || (filter === 'local' ? d.file : !d.file))).sort((a,b) => sort === 'name' ? a.name.localeCompare(b.name) : b.uploaded.localeCompare(a.uploaded))
  return <div className="space-y-5">
    <div className="flex flex-wrap items-center gap-2">
      <label className="relative min-w-36 flex-1"><Search size={16} className="absolute top-3.5 left-3 text-muted"/><input className={`${field} pl-9`} type="search" placeholder="Search documents" aria-label="Search documents" value={query} onChange={e => setQuery(e.target.value)}/></label>
      <select aria-label="Filter documents" className={`${field} w-auto`} value={filter} onChange={e => setFilter(e.target.value)}><option value="all">All PDFs</option><option value="sample">Sample PDFs</option><option value="local">Local PDFs</option></select>
      <label className="flex items-center gap-1"><ArrowDownUp size={15}/><select className={`${field} w-auto`} aria-label="Sort documents" value={sort} onChange={e => setSort(e.target.value)}><option value="recent">Newest first</option><option value="name">Name A–Z</option></select></label>
      <IconButton label="List view" pressed={!grid} onClick={() => setGrid(false)} className={!grid ? 'bg-tint text-accent' : ''}><List size={20}/></IconButton>
      <IconButton label="Grid view" pressed={grid} onClick={() => setGrid(true)} className={grid ? 'bg-tint text-accent' : ''}><LayoutGrid size={18}/></IconButton>
    </div>
    <div className="text-sm text-muted">{list.length} {list.length === 1 ? 'document' : 'documents'}{selected.filter(id => list.some(d => d.id === id)).length > 0 && ` · ${selected.filter(id => list.some(d => d.id === id)).length} selected`}</div>
    {list.length === 0 ? <div className="grid justify-items-center gap-3 rounded-xl border border-dashed border-line bg-paper p-8 text-center"><FileIcon/><h2 className="font-display text-xl font-bold">{docs.length ? 'No matching PDFs' : 'Your document library is empty'}</h2><p className="text-muted">{docs.length ? 'Try a different search or filter.' : 'Add a PDF to open it in the local reader.'}</p>{!docs.length && <button onClick={upload} className={primary}>Upload PDF</button>}</div> :
      <ul className={grid ? 'grid gap-3 sm:grid-cols-2 xl:grid-cols-3' : 'divide-y divide-line rounded-xl border border-line bg-paper'}>{list.map(doc => <li className={`flex min-w-0 flex-wrap items-center gap-2 p-3 ${grid ? 'rounded-xl border border-line bg-paper' : ''}`} key={doc.id}>
        <label className="grid size-11 shrink-0 place-items-center"><input type="checkbox" className="size-4 accent-[#a44024]" aria-label={`Select ${doc.name}`} checked={selected.includes(doc.id)} onChange={e => setSelected(s => e.target.checked ? [...s,doc.id] : s.filter(id => id !== doc.id))}/></label>
        <FileIcon/><button className="min-h-11 min-w-[8rem] flex-1 text-left hover:text-accent" onClick={() => open(doc)}><span className="block font-semibold break-words">{doc.name}</span><span className="block text-sm leading-6 text-muted">{doc.size} · {new Date(doc.uploaded).toLocaleDateString()} · {doc.file ? 'Local preview' : 'Available sample'}</span></button>
        <IconButton label={`Open ${doc.name}`} onClick={() => open(doc)}><ArrowUpRight size={17}/></IconButton>
        {!doc.file && <IconButton label={`Ask about ${doc.name}`} onClick={() => ask(doc)}><MessageSquarePlus size={17}/></IconButton>}
        <IconButton label={`Remove ${doc.name}`} onClick={() => remove(doc)}><Trash2 size={17}/></IconButton>
      </li>)}</ul>}
  </div>
}
export function Upload({ add, cancel }: { add: (file: File) => void; cancel: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File>()
  const [error, setError] = useState('')
  const [drag, setDrag] = useState(false)
  const choose = async (newFile?: File) => {
    if (!newFile) return
    const validation = validatePdf(newFile)
    if (validation) { setError(validation); setFile(undefined); return }
    if (!(await newFile.slice(0, 1024).text()).includes('%PDF-')) { setError('This file does not contain a PDF header.'); setFile(undefined); return }
    setFile(newFile); setError('')
  }
  return <div className="space-y-4 p-5">
    <p className="leading-6 text-muted">Open a PDF locally in the reader. Files are not sent to a server or indexed for AI questions in demo mode.</p>
    <div onDragOver={e => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)} onDrop={e => { e.preventDefault(); setDrag(false); void choose(e.dataTransfer.files[0]) }} className={`grid justify-items-center gap-2 rounded-xl border border-dashed p-6 ${drag ? 'border-accent bg-tint' : 'border-line bg-canvas'}`}><UploadCloud className="text-accent" size={30}/><p className="text-center font-semibold">Drop your PDF here</p><p className="text-muted">PDF only · up to 25 MB for local preview</p><button className={outline} onClick={() => input.current?.click()}>Choose PDF</button><input ref={input} className="hidden" type="file" accept=".pdf,application/pdf" onChange={e => { void choose(e.currentTarget.files?.[0]); e.currentTarget.value = '' }}/></div>
    {file && <p className="flex items-center gap-2 break-all"><FileText size={16}/> {file.name}</p>}{error && <p role="alert" className="text-accent">{error}</p>}
    <div className="flex justify-end gap-2"><button className={outline} onClick={cancel}>Cancel</button><button className={primary} disabled={!file} onClick={() => file && add(file)}>Add to library</button></div>
  </div>
}
