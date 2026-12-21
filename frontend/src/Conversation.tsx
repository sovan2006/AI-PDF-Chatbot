import { useEffect, useMemo, useRef, type FormEvent } from 'react'
import { ArrowDownToLine, ArrowRight, ArrowUp, ArrowUpRight, BookOpen, Braces, ChevronDown, CircleHelp, Copy, FileScan, FileText, FlaskConical, Layers3, Link2, LoaderCircle, Paperclip, RotateCcw, Sparkles, UploadCloud, X } from 'lucide-react'
import Markdown from 'react-markdown'
import gfm from 'remark-gfm'
import math from 'remark-math'
import katex from 'rehype-katex'
import highlight from 'rehype-highlight'
import 'katex/dist/katex.min.css'
import { isSafeExternalUrl, type Answer, type DocumentInfo, type Source } from './api'
import { card, Fade, IconButton, IntelligenceArt, Mark, primary } from './ui'

export type Exchange = { id: string; question: string; scope: string; topK: number; reply?: Answer; error?: string }
export type Thread = { id: string; title: string; updated: number; turns: Exchange[] }

const prompts = [
  [FileText, 'Summarize my document', 'Get a concise overview'],
  [Sparkles, 'Extract key insights', 'Find the most important ideas'],
  [FlaskConical, 'Explain the methodology', 'Understand the research approach'],
  [CircleHelp, 'Generate interview questions', 'Prepare questions from your PDFs'],
] as const

export function Welcome({ hasDocs, prompt, upload }: { hasDocs: boolean; prompt: (text: string) => void; upload: () => void }) {
  return <div className="relative isolate mx-auto w-full max-w-[820px] px-4 pt-5 pb-5 sm:px-8 sm:pt-7">
    <div className="pointer-events-none absolute inset-x-0 top-0 -z-10 h-[310px] bg-[radial-gradient(circle,#85a9e57d_1px,transparent_1.2px)] bg-size-[17px_17px] mask-[radial-gradient(ellipse_at_center,black_15%,transparent_70%)]"/>
    <div className="text-center"><IntelligenceArt/><div className="mx-auto mt-0.5 inline-flex items-center gap-1.5 rounded-full border border-blue-200/70 bg-soft px-3 py-1.5 text-xs font-bold tracking-[.105em] text-link"><Sparkles size={13}/> AI RESEARCH WORKSPACE</div>
      <h1 className="mt-3 font-display text-[clamp(1.85rem,3.4vw,2.65rem)] leading-[1.13] font-extrabold tracking-[-.053em]">What would you like to <span className="text-link">discover?</span></h1>
      <p className="mx-auto mt-3 max-w-[470px] text-[15px] leading-6 text-muted">Ask questions, explore ideas, and find answers<br className="hidden sm:block"/> grounded in your own documents.</p>
    </div>
    <section className="mx-auto mt-7 max-w-[660px]" aria-label="Suggested prompts">
      <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold tracking-[.11em] text-muted"><Sparkles size={14} className="text-link"/> SUGGESTED PROMPTS</div>
      <div className="grid gap-2.5 sm:grid-cols-2">
        {prompts.map(([Icon, title, description], i) => <button key={title} className={`${card} group flex min-w-0 items-center gap-3 px-3.5 py-3 text-left shadow-[0_2px_5px_#153b7706] transition-colors hover:border-blue-300 hover:bg-soft`} onClick={() => prompt(title)}>
          <span className={`grid size-10 shrink-0 place-items-center rounded-[10px] ${i % 2 ? 'bg-indigo-500/10 text-link' : 'bg-soft text-link'}`}><Icon size={18} strokeWidth={1.8}/></span><span className="min-w-0 flex-1"><span className="block font-semibold leading-5">{title}</span><span className="block text-muted">{description}</span></span><ArrowUpRight className="shrink-0 text-muted transition-colors group-hover:text-link" size={16}/>
        </button>)}
      </div>
      {!hasDocs && <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-dashed border-blue-400/55 bg-soft/70 px-4 py-3.5">
        <div className="flex min-w-0 flex-1 items-center gap-3"><span className="grid size-10 shrink-0 place-items-center rounded-xl border border-line bg-surface text-link"><UploadCloud size={20}/></span><div><h2 className="font-extrabold">Build your knowledge base</h2><p className="mt-0.5 leading-5 text-muted">Upload a PDF to start exploring.</p></div></div><button className={`${primary} whitespace-nowrap`} onClick={upload}>Upload PDFs <ArrowRight size={16}/></button>
      </div>}
    </section>
  </div>
}

export function Composer({ text, setText, input, send, upload, busy, hasDocs, state }: {
  text: string; setText: (s: string) => void; input: React.RefObject<HTMLTextAreaElement | null>; send: () => void; upload: () => void; busy: boolean; hasDocs: boolean; state: string
}) {
  useEffect(() => {
    if (!input.current) return
    input.current.style.height = '0'
    input.current.style.height = `${Math.max(44, Math.min(input.current.scrollHeight, 128))}px`
  }, [text, input])
  function submit(e: FormEvent) { e.preventDefault(); if (text.trim() && !busy) send() }
  return <div className="shrink-0 px-4 pt-2 pb-3 sm:px-8 sm:pb-4">
    <form className="mx-auto max-w-[660px] rounded-2xl border border-line bg-surface px-3 py-2 shadow-[0_8px_30px_#284b8510]" onSubmit={submit}>
      <textarea ref={input} aria-label="Ask a question about your documents" placeholder="Ask a question about your documents…" maxLength={8000} value={text} rows={1} onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (text.trim() && !busy) send() } }} className="block min-h-11 w-full resize-none rounded-lg px-2 py-3 text-[15px] leading-5 placeholder:text-muted"/>
      <div className="flex items-center justify-between gap-1"><div className="flex min-w-0 items-center gap-1"><IconButton icon={Paperclip} label="Attach PDF" onClick={upload}/><span className="truncate border-l border-line pl-3 text-muted">{hasDocs ? 'Document search' : state === 'checking' ? 'Connecting to API…' : 'Add a PDF to get started'}</span></div><button type="submit" aria-label="Send question" title="Send question" disabled={!text.trim() || busy} className="grid size-11 shrink-0 place-items-center rounded-xl bg-primary text-white hover:bg-blue-700 disabled:bg-soft disabled:text-link">{busy ? <LoaderCircle size={19} className="animate-spin"/> : <ArrowUp size={20}/>}</button></div>
    </form>
    <p className="mx-auto mt-2 text-center text-sm text-muted">AI can make mistakes. Verify important details with the original sources.</p>
  </div>
}

type Node = { type: string; value?: string; url?: string; children?: Node[] }
function citationPlugin(tree: Node, ranks: Set<number>) {
  function walk(node: Node) {
    if (!node.children || node.type === 'link') return
    node.children = node.children.flatMap(child => {
      if (child.type !== 'text' || !child.value) { walk(child); return [child] }
      return child.value.split(/(\[Source\s+\d+\])/gi).filter(Boolean).map(part => {
        const rank = Number(/^\[Source\s+(\d+)\]$/i.exec(part)?.[1])
        return ranks.has(rank) ? { type: 'link', url: `#documind-source-${rank}`, children: [{ type: 'text', value: `Source ${rank}` }] } : { type: 'text', value: part }
      })
    })
  }
  walk(tree)
}

function AnswerMarkdown({ answer, sources, onSource }: { answer: string; sources: Source[]; onSource: (rank: number) => void }) {
  const rankKey = sources.map(s => s.rank).join(',')
  const plugins = useMemo(() => {
    const rankSet = new Set(sources.map(s => s.rank))
    return [gfm, math, () => (tree: Node) => citationPlugin(tree, rankSet)]
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rankKey])
  return <Markdown remarkPlugins={plugins} rehypePlugins={[katex, highlight]} components={{
    table: ({ children }) => <div className="overflow-auto"><table>{children}</table></div>,
    a: ({ href, children }) => {
      const rank = /^#documind-source-(\d+)$/.exec(href || '')?.[1]
      return rank && sources.some(s => s.rank === Number(rank))
        ? <button className="inline-flex min-h-11 items-center rounded-lg bg-soft px-2 font-semibold text-link hover:underline" onClick={() => onSource(Number(rank))}>{children}</button>
        : isSafeExternalUrl(href)
          ? <a href={href} target="_blank" rel="noreferrer">{children}</a>
          : <span>{children}</span>
    },
  }}>{answer}</Markdown>
}

export function Messages({ thread, pending, compact, show, retry, copy, download }: {
  thread: Thread; pending?: string; compact: boolean; show: (turn: Exchange, rank?: number) => void; retry: (turn: Exchange) => void; copy: (s: string) => void; download: (s: string) => void
}) {
  const scroll = useRef<HTMLDivElement>(null)
  const nearBottom = useRef(true)
  useEffect(() => {
    if (scroll.current && nearBottom.current) scroll.current.scrollTop = scroll.current.scrollHeight
  }, [thread.turns, pending])
  return <div ref={scroll} onScroll={e => { const el = e.currentTarget; nearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 100 }} className="min-h-0 flex-1 overflow-y-auto">
    <div className={`mx-auto max-w-[744px] px-4 py-7 sm:px-8 ${compact ? 'space-y-4' : 'space-y-8'}`}>
      {thread.turns.map(turn => <div key={turn.id}>
        <Fade className="ml-auto w-fit max-w-[92%] rounded-2xl rounded-br-sm border border-line bg-soft px-4 py-3 leading-6 whitespace-pre-wrap [overflow-wrap:anywhere]">{turn.question}</Fade>
        <Fade className="mt-5 flex items-start gap-3"><Mark small/><div className="min-w-0 flex-1 pt-1">
          <div className="mb-2 font-display font-extrabold">DocuMind AI</div>
          {turn.id === pending ? <div className="flex items-center gap-2 text-muted" role="status"><LoaderCircle size={17} className="animate-spin"/> Searching documents and generating an answer…</div> : turn.error || !turn.reply ?
            <div className="rounded-xl border border-line bg-surface p-3"><p className="text-danger" role="alert">{turn.error || 'This request did not finish.'}</p><button disabled={!!pending} className="mt-1 inline-flex min-h-11 items-center gap-2 font-semibold text-link disabled:opacity-50" onClick={() => retry(turn)}><RotateCcw size={16}/> Retry</button></div>
            : <><div className={`space-y-3 [overflow-wrap:anywhere] [&_a]:text-link [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-line [&_blockquote]:pl-3 [&_h2]:text-lg [&_h2]:font-extrabold [&_h3]:font-bold [&_ol]:list-decimal [&_ol]:pl-6 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:border [&_pre]:border-line [&_pre]:bg-[var(--code-bg)] [&_pre]:p-3 [&_pre]:text-[var(--code-fg)] [&_table]:border-collapse [&_td]:border [&_td]:border-line [&_td]:p-2 [&_th]:border [&_th]:border-line [&_th]:p-2 [&_ul]:list-disc [&_ul]:pl-6 [&_.katex-display]:overflow-auto ${compact ? 'leading-6' : 'leading-7'}`}>
              <AnswerMarkdown answer={turn.reply.answer} sources={turn.reply.sources} onSource={r => show(turn, r)}/>
            </div><div className="mt-2 flex flex-wrap items-center gap-1"><IconButton icon={Copy} label="Copy answer" onClick={() => copy(turn.reply!.answer)}/><IconButton icon={RotateCcw} label="Regenerate answer" disabled={!!pending} onClick={() => retry(turn)}/><IconButton icon={BookOpen} label="View sources" onClick={() => show(turn)}/><IconButton icon={ArrowDownToLine} label="Export answer" onClick={() => download(turn.reply!.answer)}/></div></>}
        </div></Fade>
      </div>)}
    </div>
  </div>
}

export function Evidence({ close, turn, rank, select, documents, scope, topK, model, open }: {
  close: () => void; turn?: Exchange; rank?: number; select: (n?: number) => void; documents: DocumentInfo[]; scope: string; topK: number; model?: string; open: (d: DocumentInfo, page: number) => void
}) {
  const sources = turn?.reply?.sources || []
  return <div className="flex h-full min-h-0 flex-col bg-surface">
    <div className="flex min-h-[69px] items-center gap-2.5 border-b border-line px-4"><div className="grid size-9 shrink-0 place-items-center rounded-xl bg-soft text-link"><Layers3 size={17}/></div><h2 className="min-w-0 flex-1 font-display text-base font-extrabold">Source Evidence</h2><IconButton icon={X} label="Close source evidence" onClick={close}/></div>
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5">
      <div className="flex items-center justify-between gap-2"><p className="text-xs font-semibold tracking-[.11em] text-muted">RETRIEVED SOURCES</p><span className="rounded-md border border-line bg-rail px-2 py-0.5 font-mono text-xs text-muted">{sources.length}</span></div>
      {!sources.length ? <div className="mx-auto mt-9 flex max-w-[235px] flex-col items-center text-center"><div className="relative grid size-[74px] place-items-center rounded-[22px] border border-line bg-soft text-link"><div className="absolute inset-2 rounded-[16px] border border-dashed border-blue-400/55"/><FileScan size={30} strokeWidth={1.45}/></div><h3 className="mt-4 text-base font-extrabold">{turn?.reply ? 'No relevant sources' : 'No sources yet'}</h3><p className="mt-1.5 leading-6 text-muted">{turn?.reply ? 'The answer did not include relevant document passages.' : 'Sources will appear here when you ask a question about your documents.'}</p></div>
      : <div className="mt-4 space-y-3">{sources.map(source => {
        const doc = documents.find(d => d.id === source.document_id)
        return <SourceCard key={source.rank} source={source} active={rank === source.rank} select={() => select(rank === source.rank ? undefined : source.rank)} open={doc?.file_available && source.page ? () => open(doc, source.page!) : undefined}/>
      })}</div>}
      <div className="mt-7 rounded-xl border border-line bg-rail p-3.5"><div className="flex items-center gap-2 font-semibold"><Link2 size={17} className="text-link"/> How citations work</div><p className="mt-2 leading-6 text-muted">Source cards show where answers draw from your PDFs, including page and chunk details when available.</p></div>
    </div>
    <details className="group shrink-0 border-t border-line bg-rail">
      <summary className="flex min-h-14 list-none items-center gap-2 px-4 font-semibold"><Braces size={17} className="text-link"/> RAG Engine Insights <ChevronDown size={16} className="ml-auto text-muted transition-transform group-open:rotate-180"/></summary>
      <div className="max-h-[38dvh] overflow-y-auto px-4 pb-4"><dl className="space-y-1 text-muted"><div><dt className="inline font-semibold text-ink">Method: </dt><dd className="inline">Hybrid (dense + BM25)</dd></div><div><dt className="inline font-semibold text-ink">Embeddings: </dt><dd className="inline">{model || 'all-MiniLM-L6-v2'}</dd></div><div><dt className="inline font-semibold text-ink">Storage: </dt><dd className="inline">ChromaDB</dd></div><div><dt className="inline font-semibold text-ink">Top K: </dt><dd className="inline">{turn?.topK ?? topK}</dd></div><div><dt className="inline font-semibold text-ink">Scope: </dt><dd className="inline break-all">{documents.find(d => d.id === (turn?.scope ?? scope))?.filename || ((turn?.scope ?? scope) ? 'Document unavailable' : 'All documents')}</dd></div></dl>
        <ol className="mt-3 space-y-1 text-muted">{['User question', 'Query embedding', 'Dense search + BM25', 'Reciprocal rank fusion', 'Relevant chunks', 'Context builder', 'Gemini LLM', 'Answer + sources'].map((step, i) => <li key={step} className="flex items-center gap-2"><span className="rounded bg-soft px-1.5 font-mono text-xs text-link">{i + 1}</span>{step}</li>)}</ol>
      </div>
    </details>
  </div>
}

function SourceCard({ source, active, select, open }: { source: Source; active: boolean; select: () => void; open?: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { if (active) ref.current?.scrollIntoView({ block: 'nearest' }) }, [active])
  return <div ref={ref} className={`rounded-xl border ${active ? 'border-primary bg-soft' : 'border-line bg-surface'}`}>
    <button aria-expanded={active} onClick={select} className="flex w-full items-start gap-2 rounded-xl p-3 text-left"><FileText size={17} className="mt-0.5 shrink-0 text-link"/><span className="min-w-0 flex-1"><span className="block font-mono text-xs text-link">SOURCE {source.rank}</span><span className="mt-1 block break-words font-semibold">{source.file}</span><span className="mt-1 block text-muted">{source.page == null ? 'Page unavailable' : `Page ${source.page}`}{source.chunk_index != null && ` · Chunk ${source.chunk_index}`}</span></span><ChevronDown size={16} className={`shrink-0 text-muted transition-transform ${active ? 'rotate-180' : ''}`}/></button>
    {active && <Fade className="border-t border-line px-3 py-2 text-muted">{source.similarity_score != null && <p>Semantic similarity: <span className="font-mono">{source.similarity_score.toFixed(4)}</span></p>}{source.hybrid_score != null && <p>Hybrid RRF: <span className="font-mono">{source.hybrid_score.toFixed(4)}</span></p>}{!open && source.similarity_score == null && source.hybrid_score == null && <p>No additional source details.</p>}{open && <button className="inline-flex min-h-11 items-center gap-2 font-semibold text-link hover:underline" onClick={open}>Open cited page <ArrowUpRight size={16}/></button>}</Fade>}
  </div>
}
