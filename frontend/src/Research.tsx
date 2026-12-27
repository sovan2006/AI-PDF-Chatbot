import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, BookOpen, Check, ChevronDown, Copy, ExternalLink, FileText, Globe2, Layers, Link2, PanelRightClose, Plus, ScanLine, X } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { pageContent, statusCopy, type Citation, type Conversation, type DocumentRecord, type Language, type Turn } from './domain'
import { action, FileIcon, IconButton, outline } from './ui'

const languages = [['auto', 'Auto detect'], ['en', 'English'], ['bn', 'Bengali'], ['hi', 'Hindi']] as const
const intro = 'The key difference is whether the training data has labels. Supervised learning predicts known outcomes, while unsupervised learning discovers patterns without predefined answers.'
const explanations = [
  { title: 'Supervised learning', description: 'Learns from labeled examples, where each input has a known output. The goal is to predict a label or value for a new input.', example: 'Classifying an email as spam or not spam.' },
  { title: 'Unsupervised learning', description: 'Works with unlabeled data. Instead of predicting a known outcome, the model looks for patterns, groups, or underlying structure.', example: 'Grouping similar articles by topic without predefined categories.' },
]
function Cite({ source, active, onSelect }: { source: Citation; active: boolean; onSelect: (id: number) => void }) {
  return <button aria-label={`Inspect citation ${source.id}, page ${source.page}`} aria-pressed={active} onClick={() => onSelect(source.id)} className={`ml-1 inline-flex min-h-11 min-w-9 items-center justify-center align-middle font-mono text-xs font-semibold text-accent`}><span className={`grid size-6 place-items-center rounded-[5px] border ${active ? 'border-accent/40 bg-tint' : 'border-transparent bg-rail hover:border-accent/40'}`}>{source.id}</span></button>
}

function Answer({ turn, selected, select, retry, documentName }: { turn: Turn; selected?: number; select: (turn: Turn, id: number) => void; retry: () => void; documentName: (id: string) => string }) {
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(turn.answer ?? [intro, ...explanations.map(e => `${e.title}: ${e.description}\nExample: ${e.example}`)].join('\n\n'))
      setCopied(true); setCopyError(false)
    } catch { setCopyError(true) }
  }
  return <article className="mb-6 mt-5 sm:mt-7">
    <div className="mb-3 flex items-center gap-2.5">
      <span className="grid size-8 shrink-0 place-items-center rounded-[9px] bg-tint text-accent"><ScanLine size={17} strokeWidth={1.8}/></span>
      <span className="font-display text-[15px] font-extrabold">DocuMind AI</span>
      {turn.status === 'answered' && <><span aria-hidden="true" className="size-1 rounded-full bg-muted/50"/><span className="text-sm text-muted">Source-grounded answer</span></>}
    </div>
    <div className="sm:pl-[42px]">
      {turn.status !== 'answered' ? <div role="status" className="rounded-xl border border-line bg-paper p-4 leading-6 text-muted">{turn.status === 'processing' && <span className="mr-2 inline-block size-2 animate-pulse rounded-full bg-accent"/>}{statusCopy[turn.status]}
        {turn.status === 'failed' && <button className={`${outline} mt-3 flex`} onClick={retry}>Retry question</button>}
        {turn.status === 'insufficient_evidence' && <p className="mt-2">Try rephrasing your question or selecting a different source.</p>}</div>
      : <>
        {turn.answer ? <div className="space-y-3 leading-7 [&_h2]:font-bold [&_li]:ml-5 [&_li]:list-disc [&_table]:w-full [&_td]:border [&_td]:border-line [&_td]:p-2 [&_th]:border [&_th]:border-line [&_th]:p-2 overflow-x-auto"><Markdown skipHtml remarkPlugins={[remarkGfm]} components={{
          a: ({children}) => <span>{children}</span>,
          img: () => null,
          p: ({children}) => <p>{Array.isArray(children) ? children.map((child, i) => typeof child === 'string' ? child.split(/(\[\d+\])/).map((part, k) => { const c = /^\[(\d+)\]$/.exec(part); const source = c && turn.citations.find(s => s.id === Number(c[1])); return source ? <Cite key={`${i}-${k}`} source={source} active={selected === source.id} onSelect={id => select(turn, id)} /> : part }) : child) : children}</p>,
        }}>{turn.answer}</Markdown></div> : <>
          <p className="max-w-[65ch] text-[15px] leading-[1.75]">{intro}</p>
          <div className="mt-4 space-y-3.5">{explanations.map((item, i) => <section key={item.title} className="border-l-2 border-line pl-4">
            <h3 className="font-display text-[16px] font-extrabold leading-6">{item.title}</h3>
            <p className="max-w-[63ch] text-[15px] leading-[1.65]">{item.description}{turn.citations[i] && <Cite source={turn.citations[i]} active={selected === turn.citations[i].id} onSelect={id => select(turn, id)}/>}</p>
            <p className="text-sm leading-6 text-muted"><span className="font-semibold">Example:</span> {item.example}</p>
          </section>)}</div>
        </>}
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-2">
          <IconButton label={copied ? 'Answer copied' : 'Copy answer'} onClick={copy}>{copied ? <Check size={17}/> : <Copy size={16}/>}</IconButton>
          {copyError && <span role="status" className="text-accent">Clipboard unavailable.</span>}
          {turn.citations.length > 0 && <button onClick={() => select(turn, turn.citations[0].id)} className={`${action} max-w-full justify-start text-muted`}><Link2 size={16} className="shrink-0 text-accent"/><span className="truncate">{documentName(turn.citations[0].documentId)}</span><span className="shrink-0 rounded-md bg-rail px-2 py-1 font-mono text-xs">{turn.citations.length} citations</span></button>}
        </div>
      </>}
    </div>
  </article>
}

export function ConversationView({ conversation, docs, scope, setScope, selected, select, send, retry, openScope }: {
  conversation: Conversation; docs: DocumentRecord[]; scope: string[]; setScope: (value: string[]) => void; selected?: { turnId: string; id: number }; select: (turn: Turn, id: number) => void; send: (question: string, language: Language) => void; retry: (turn: Turn) => void; openScope: () => void
}) {
  const [question, setQuestion] = useState('')
  const [language, setLanguage] = useState<Language>('auto')
  const body = useRef<HTMLDivElement>(null)
  const textarea = useRef<HTMLTextAreaElement>(null)
  const busy = conversation.turns.some(t => t.status === 'processing')
  const count = conversation.turns.length
  useEffect(() => { if (count > 1 || (count === 1 && conversation.id !== 'learning')) body.current?.scrollTo({top: body.current.scrollHeight}); }, [count, conversation.id, busy])
  const submit = () => { const value = question.trim(); if (!value || question.length > 4000 || busy) return; send(value, language); setQuestion('') }
  const scoped = docs.filter(d => scope.includes(d.id))
  return <section className="flex min-h-0 min-w-0 flex-1 flex-col bg-canvas" aria-label="Conversation">
    <div ref={body} className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:thin]">
      <div className="mx-auto w-full max-w-[820px] px-4 pt-7 sm:px-8 lg:px-10 lg:pt-8 2xl:px-12">
        <div className="mb-2 flex items-center gap-2 font-mono text-xs font-medium tracking-[.13em] text-accent uppercase"><span className="h-px w-4 bg-accent"/> Research conversation</div>
        <h1 className="font-display text-[32px] leading-tight font-extrabold tracking-[-.05em] sm:text-[38px]">{conversation.title}</h1>
        <button onClick={openScope} className="mt-2 flex min-h-11 max-w-full items-center gap-2 text-left text-sm font-medium text-muted hover:text-accent"><span className="grid size-6 shrink-0 place-items-center rounded-md bg-tint text-accent"><Layers size={13}/></span><span className="truncate">{scoped.length === 1 ? scoped[0].name : scope.length > 1 ? `${scope.length} selected documents` : 'All workspace documents'}</span><ChevronDown size={14} className="shrink-0"/></button>
        <div className="mt-3 border-t border-line pt-5">
          {count === 0 && <div className="mx-auto max-w-md py-10 text-center"><span className="mx-auto mb-4 grid size-14 place-items-center rounded-2xl bg-tint text-accent"><BookOpen size={25}/></span><h2 className="font-display text-2xl font-extrabold">Start with a question</h2><p className="mt-2 leading-6 text-muted">Choose your sources, then ask a question. The demo includes a sample answer about learning paradigms.</p><button onClick={() => { setQuestion('What is the difference between supervised and unsupervised learning?'); textarea.current?.focus() }} className={`${outline} mt-4`}>Try the sample question <ArrowRight size={16}/></button></div>}
          {conversation.turns.map(turn => <div key={turn.id}>
            <div className="ml-auto w-fit max-w-[88%] sm:max-w-[79%]"><div className="mb-1.5 text-right font-mono text-xs font-medium tracking-wider text-muted uppercase">You</div><p className="rounded-2xl rounded-tr-sm border border-accent/15 bg-tint px-4 py-3 text-[15px] leading-6 break-words">{turn.question}</p></div>
            <Answer turn={turn} selected={selected?.turnId === turn.id ? selected.id : undefined} select={select} retry={() => retry(turn)} documentName={id => docs.find(d => d.id === id)?.name ?? 'Source document'}/>
          </div>)}
        </div>
      </div>
    </div>
    <div className="mx-auto w-full max-w-[820px] px-4 pb-3 sm:px-8 lg:px-10 2xl:px-12">
      <form onSubmit={e => { e.preventDefault(); submit() }} className="rounded-xl border border-line bg-paper p-2 shadow-[0_3px_14px_#2520170b] focus-within:border-accent/60">
        <textarea ref={textarea} aria-label="Ask a question about your documents" placeholder="Ask a question about your documents…" rows={1} maxLength={4000} value={question} onChange={e => setQuestion(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && window.matchMedia('(pointer: fine)').matches) { e.preventDefault(); submit() } }} className="block min-h-11 w-full resize-y rounded-lg px-2.5 py-3 text-[15px] placeholder:text-muted focus-visible:outline-none"/>
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 px-0.5">
          {scoped.length === 1 && <button type="button" onClick={() => setScope([])} title="Remove selected document filter" aria-label={`Remove ${scoped[0].name} filter`} className="flex min-h-11 max-w-[46%] items-center gap-2 rounded-lg bg-rail px-2.5 text-muted hover:text-accent"><FileText size={14} className="shrink-0"/><span className="truncate">{scoped[0].name.replace(/\.pdf$/i, '')}</span><X size={14} className="shrink-0"/></button>}
          <IconButton label="Select document scope" onClick={openScope}><Plus size={18}/></IconButton>
          <label className="flex min-h-11 items-center gap-1 rounded-lg px-1 text-muted"><Globe2 size={15} aria-hidden="true"/><select aria-label="Answer language" value={language} onChange={e => setLanguage(e.target.value as Language)} className="min-h-11 max-w-28 bg-paper text-sm">{languages.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
          {question.length >= 3600 && <span role="status" className="font-mono text-xs text-muted">{question.length}/4000</span>}
          <button type="submit" aria-label="Send question" disabled={!question.trim() || busy} className="ml-auto grid size-11 shrink-0 place-items-center rounded-lg bg-[#a44024] text-white hover:bg-[#86331d] disabled:bg-rail disabled:text-muted"><ArrowUp size={20}/></button>
        </div>
      </form>
      <p className="mt-2.5 text-center text-sm text-muted"><span className="hidden lg:inline">Enter to send · Shift+Enter for a new line <span aria-hidden="true">·</span> </span>Always verify important details in the original source.</p>
    </div>
  </section>
}

export function Evidence({ item, sources, doc, select, close, open }: { item?: Citation; sources: Citation[]; doc?: DocumentRecord; select: (id: number) => void; close: () => void; open: (doc: DocumentRecord, page: number) => void }) {
  const [tab, setTab] = useState<'evidence' | 'related'>('evidence')
  const content = item && doc ? pageContent(doc, item.page) : undefined
  return <section className="flex h-full min-h-0 flex-col bg-paper" aria-label="Source evidence">
    <div className="flex items-center justify-between gap-2 px-4 pt-3 xl:px-5">
      <div className="flex items-center gap-2.5"><span className="grid size-8 place-items-center rounded-lg bg-tint text-accent"><BookOpen size={16}/></span><h2 className="font-display text-lg font-extrabold tracking-[-.035em]">Source evidence</h2></div>
      <IconButton label="Close source evidence" onClick={close}><PanelRightClose size={18}/></IconButton>
    </div>
    <div className="flex gap-5 border-b border-line px-4 xl:px-5" aria-label="Source views">
      {(['evidence','related'] as const).map(mode => <button key={mode} aria-pressed={tab === mode} onClick={() => setTab(mode)} className={`min-h-11 border-b-2 text-sm font-semibold ${tab === mode ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-ink'}`}>{mode === 'evidence' ? 'Selected citation' : `All sources (${sources.length})`}</button>)}
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-5 pb-4 [scrollbar-width:thin] xl:px-5">
      {!item || !doc ? <div className="grid justify-items-center gap-3 px-3 py-12 text-center text-muted"><BookOpen size={25}/><p>Citations will appear here when an answer includes evidence.</p></div> : tab === 'related' ? <div className="space-y-2">{sources.map(s => <button key={s.id} onClick={() => { select(s.id); setTab('evidence') }} className={`${outline} w-full justify-start text-left`}><span className="text-accent">{s.id}</span> {s.heading}<span className="ml-auto text-muted">p. {s.page}</span></button>)}</div> : <>
        <div className="flex items-center gap-3"><FileIcon/><div className="min-w-0"><h3 className="font-display text-[15px] leading-5 font-extrabold break-words">{doc.name}</h3><p className="mt-1 font-mono text-xs text-muted">PDF <span aria-hidden="true">·</span> Page {item.page} of {doc.pages ?? '—'}</p></div></div>
        <div className="mt-4 rounded-xl border border-line bg-canvas p-3.5">
          <div className="flex items-center justify-between gap-2"><span className="inline-flex items-center gap-2 font-mono text-xs font-semibold tracking-[.08em] text-accent uppercase"><span className="grid size-6 place-items-center rounded-md bg-tint">{item.id}</span> Exact quotation</span><span className="font-mono text-xs text-muted">p. {item.page}</span></div>
          <blockquote className="mt-2.5 border-l-2 border-accent/55 pl-3 text-sm leading-[1.65]">“{item.quote}”</blockquote>
        </div>
        <div className="mt-4 overflow-hidden rounded-xl border border-line">
          <div className="flex min-h-10 items-center justify-between gap-2 border-b border-line px-3 text-sm font-semibold"><span className="flex items-center gap-2"><FileText size={15} className="text-muted"/> PDF preview</span><span className="font-mono text-xs text-muted">{item.page} / {doc.pages ?? '—'}</span></div>
          <div className="bg-rail px-5 pt-3">
            <div aria-hidden="true" className="mx-auto h-[146px] max-w-[253px] overflow-hidden rounded-t-sm border border-[#e4ded4] bg-[#fffefa] px-4 pt-3 text-[#312c26] shadow-[0_2px_7px_#35271312]">
              <div className="mb-2 truncate border-b border-[#e4ded4] pb-1 font-mono text-xs tracking-tight text-[#715747]">MACHINE LEARNING FOUNDATIONS</div>
              <div className="font-display text-sm font-extrabold">{content?.title}</div>
              <div className="mt-1 border-l-2 border-[#bb623d] bg-[#fae8db] px-1.5 py-1 text-xs leading-4">{content?.text}</div>
              <div className="mt-2 font-display text-sm font-bold">{content?.sub}</div>
            </div>
          </div>
          <button onClick={() => open(doc, item.page)} className="flex min-h-11 w-full items-center justify-center gap-2 border-t border-line font-semibold text-accent hover:bg-tint">Open page {item.page} <ExternalLink size={14}/></button>
        </div>
        <div className="mt-3 flex items-center justify-between gap-2">
          <IconButton label="Previous citation" disabled={sources[0]?.id === item.id} onClick={() => { const previous = sources[sources.findIndex(c => c.id === item.id) - 1]; if (previous) select(previous.id) }}><ArrowLeft size={16}/></IconButton>
          <span className="font-mono text-xs text-muted">Citation {sources.findIndex(c => c.id === item.id) + 1} of {sources.length}</span>
          <IconButton label="Next citation" disabled={sources.at(-1)?.id === item.id} onClick={() => { const next = sources[sources.findIndex(c => c.id === item.id) + 1]; if (next) select(next.id) }}><ArrowRight size={16}/></IconButton>
        </div>
      </>}
    </div>
    <div className="flex items-center gap-2 border-t border-line px-4 py-3 text-sm text-muted xl:px-5"><ArrowDown size={15} className="shrink-0 text-accent"/> Follow citations back to the source.</div>
  </section>
}
