import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowUpRight, BookOpen, ChevronDown, ChevronRight, Clock3, CloudOff, Database, FileText, History, KeyRound, Menu, MessageSquare, Moon, PanelLeftClose, PanelLeftOpen, PanelRight, Pencil, Plus, Search, Settings, Sun, Trash2, UploadCloud, X } from 'lucide-react'
import { api, ApiError, clearApiToken, getApiToken, setApiToken, type ApiState, type DocumentInfo, type Stats } from './api'
import { Composer, Evidence, Messages, Welcome, type Exchange, type Thread } from './Conversation'
import { Library, Upload } from './Library'
import { Brand, card, Fade, field, Github, IconButton, Landing, Mark, Modal, outline, primary, repo } from './ui'

const Reader = lazy(() => import('./Reader'))
const views = [
  ['chat', 'AI Workspace', MessageSquare],
  ['library', 'Knowledge Base', BookOpen],
  ['upload', 'Upload Documents', UploadCloud],
  ['history', 'Chat History', History],
  ['settings', 'Settings', Settings],
] as const
type View = typeof views[number][0]
type Preferences = { theme: 'light' | 'dark' | 'system'; scope: string; topK: number; compact: boolean }
const defaults: Preferences = { theme: 'system', scope: '', topK: 5, compact: false }
const stateKey = 'documind-preferences-v1'
const historyKey = 'documind-history-v1'

function readLocal<T>(key: string, fallback: T): T {
  try { return JSON.parse(localStorage.getItem(key) || 'null') ?? fallback } catch { return fallback }
}
function saveLocal(key: string, value: unknown): boolean {
  try { localStorage.setItem(key, JSON.stringify(value)); return true } catch { return false }
}
function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url; link.download = `${name.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'documind'}.md`; link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function dateLabel(timestamp: number) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(timestamp)
}
function Scope({ docs, value, set, label = 'Document search scope' }: { docs: DocumentInfo[]; value: string; set: (s: string) => void; label?: string }) {
  return <label className={`${field} relative flex min-w-0 items-center gap-2 pl-3 pr-1 text-muted`}><FileText size={16} className="pointer-events-none shrink-0 text-link"/><select aria-label={label} className="min-h-10 min-w-0 flex-1 appearance-none truncate rounded-md pr-7 font-medium text-ink" value={value} onChange={e => set(e.target.value)}><option value="">All documents</option>{value && !docs.some(d => d.id === value) && <option value={value}>Document unavailable</option>}{docs.map(d => <option key={d.id} value={d.id}>{d.filename}</option>)}</select><ChevronDown size={15} className="pointer-events-none absolute right-2.5"/></label>
}

export default function App() {
  const [landing, setLanding] = useState(() => location.hash.startsWith('#about'))
  const [view, setView] = useState<View>('chat')
  const [prefs, setPrefs] = useState(() => ({ ...defaults, ...readLocal(stateKey, defaults) }))
  const [threads, setThreads] = useState<Thread[]>(() => readLocal(historyKey, []))
  const [threadId, setThreadId] = useState<string>()
  const [text, setText] = useState('')
  const [scope, setScope] = useState(prefs.scope)
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [stats, setStats] = useState<Stats>()
  const [status, setStatus] = useState<ApiState>('checking')
  const [sidebar, setSidebar] = useState(true)
  const [mobileNav, setMobileNav] = useState(false)
  const [evidence, setEvidence] = useState(() => matchMedia('(min-width: 1024px)').matches)
  const [sourceTurn, setSourceTurn] = useState<string>()
  const [rank, setRank] = useState<number>()
  const [reader, setReader] = useState<{ doc: DocumentInfo; page: number }>()
  const [pending, setPending] = useState<{ thread: string; turn: string }>()
  const [notice, setNotice] = useState('')
  const [search, setSearch] = useState('')
  const [dialog, setDialog] = useState<{ action: 'rename' | 'delete' | 'clear' | 'delete-doc'; id: string; title: string }>()
  const [authModal, setAuthModal] = useState(false)
  const [tokenInput, setTokenInput] = useState(() => getApiToken())
  const [hasToken, setHasToken] = useState(() => Boolean(getApiToken()))
  const [authError, setAuthError] = useState('')
  const [authBusy, setAuthBusy] = useState(false)
  const [dark, setDark] = useState(false)
  const input = useRef<HTMLTextAreaElement>(null)
  const navToggle = useRef<HTMLButtonElement>(null)
  const evidenceToggle = useRef<HTMLButtonElement>(null)
  const navPanel = useRef<HTMLElement>(null)
  const evidencePanel = useRef<HTMLElement>(null)
  const middle = useRef<HTMLDivElement>(null)
  const nextRefresh = useRef<AbortController | null>(null)
  const busy = useRef(false)
  const thread = threads.find(t => t.id === threadId)
  const latest = thread?.turns.find(t => t.id === sourceTurn) || [...(thread?.turns ?? [])].reverse().find(t => t.reply)
  const ordered = [...threads].sort((a, b) => b.updated - a.updated)
  const showRight = (view === 'chat' && evidence) || !!reader

  const refresh = useCallback(() => {
    nextRefresh.current?.abort()
    const controller = new AbortController()
    nextRefresh.current = controller
    setStatus('checking')
    const timeout = window.setTimeout(() => controller.abort('timeout'), 35000)
    void Promise.allSettled([api.health(controller.signal), api.readiness(controller.signal), api.documents(controller.signal), api.stats(controller.signal)]).then(([healthRes, readyRes, docsRes, statsRes]) => {
      if (controller.signal.aborted && controller.signal.reason !== 'timeout') return
      const failures = [healthRes, readyRes, docsRes, statsRes].filter(r => r.status === 'rejected')
      const unauth = failures.some(r => r.status === 'rejected' && r.reason instanceof ApiError && r.reason.status === 401)
      if (unauth) {
        setStatus('unauthorized')
        setDocs([])
        setStats(undefined)
        setAuthModal(true)
        return
      }
      const configError = failures.some(r => r.status === 'rejected' && r.reason instanceof ApiError && r.reason.kind === 'configuration')
      if (configError) { setStatus('configuration_error'); setDocs([]); setStats(undefined); return }
      if (docsRes.status === 'fulfilled') setDocs(docsRes.value)
      else setDocs([])
      if (statsRes.status === 'fulfilled') setStats(statsRes.value)
      else setStats(undefined)
      if (healthRes.status === 'fulfilled' && readyRes.status === 'fulfilled' && readyRes.value.status === 'ready' && docsRes.status === 'fulfilled' && statsRes.status === 'fulfilled') setStatus('online')
      else if (healthRes.status === 'fulfilled') setStatus('degraded')
      else if (failures.some(r => r.status === 'rejected' && r.reason instanceof ApiError && (r.reason.status === 504 || r.reason.kind === 'timeout'))) setStatus('timeout')
      else if (failures.some(r => r.status === 'rejected' && r.reason instanceof ApiError && [502, 503].includes(r.reason.status ?? 0))) setStatus('initializing')
      else { setStatus('offline'); setDocs([]); setStats(undefined) }
    }).finally(() => clearTimeout(timeout))
  }, [])
  useEffect(() => { refresh(); return () => nextRefresh.current?.abort() }, [refresh])
  useEffect(() => {
    if (!saveLocal(historyKey, threads)) setNotice('Browser storage is full. Older chat history may not persist.')
  }, [threads])
  useEffect(() => {
    if (!saveLocal(stateKey, prefs)) setNotice('Browser storage is full. Preference changes may not persist.')
  }, [prefs])
  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)')
    const apply = () => { const value = prefs.theme === 'dark' || (prefs.theme === 'system' && media.matches); document.documentElement.dataset.theme = value ? 'dark' : 'light'; setDark(value) }
    apply(); media.addEventListener('change', apply)
    return () => media.removeEventListener('change', apply)
  }, [prefs.theme])
  useEffect(() => { if (!notice) return; const timer = setTimeout(() => setNotice(''), 5000); return () => clearTimeout(timer) }, [notice])
  useEffect(() => {
    const sync = () => setLanding(location.hash.startsWith('#about'))
    addEventListener('hashchange', sync)
    return () => removeEventListener('hashchange', sync)
  }, [])
  useEffect(() => {
    const isOverlay = () => mobileNav ? matchMedia('(max-width: 767px)').matches : showRight && matchMedia('(max-width: 1023px)').matches
    if (!isOverlay()) return
    const panel = mobileNav ? navPanel.current : evidencePanel.current
    if (!panel) return
    const previous = document.activeElement
    const selectors = 'button:not(:disabled), a[href], input:not(:disabled), summary, select'
    const focusables = () => Array.from(panel.querySelectorAll<HTMLElement>(selectors)).filter(el => el.getClientRects().length)
    focusables()[0]?.focus()
    function key(event: KeyboardEvent) {
      if (!isOverlay()) return
      if (event.key === 'Escape' && !document.fullscreenElement) {
        if (mobileNav) setMobileNav(false)
        else if (reader) setReader(undefined)
        else setEvidence(false)
      }
      if (event.key === 'Tab') {
        const items = focusables()
        if (!items.length) return
        if (event.shiftKey && document.activeElement === items[0]) { event.preventDefault(); items.at(-1)?.focus() }
        else if (!event.shiftKey && document.activeElement === items.at(-1)) { event.preventDefault(); items[0].focus() }
      }
    }
    document.addEventListener('keydown', key)
    return () => {
      document.removeEventListener('keydown', key)
      if (previous instanceof HTMLElement && previous.isConnected && previous.getClientRects().length) previous.focus()
      else (mobileNav ? navToggle : evidenceToggle).current?.focus()
    }
  }, [mobileNav, showRight, reader, landing])

  function go(next: View) { setView(next); setMobileNav(false); setReader(undefined) }
  function newChat(documentScope = prefs.scope) { setThreadId(undefined); setText(''); setScope(documentScope); setSourceTurn(undefined); setRank(undefined); go('chat') }
  function reopen(t: Thread) { setThreadId(t.id); setText(''); setScope(t.turns.at(-1)?.scope ?? prefs.scope); setSourceTurn(undefined); setRank(undefined); go('chat') }
  function theme() { setPrefs(p => ({ ...p, theme: dark ? 'light' : 'dark' })) }
  function openDoc(doc: DocumentInfo, page = 1) { setMobileNav(false); setReader({ doc, page }) }
  function show(turn: Exchange, sourceRank?: number) { setReader(undefined); setSourceTurn(turn.id); setRank(sourceRank); setEvidence(true) }
  function retryOrUnlock() { if (status === 'unauthorized') setAuthModal(true); else refresh() }
  function updateTurn(id: string, turn: Exchange) {
    setThreads(items => items.map(t => t.id === id ? { ...t, updated: Date.now(), turns: t.turns.map(old => old.id === turn.id ? turn : old) } : t))
  }
  async function ask(existing?: Exchange) {
    const question = existing?.question || text.trim()
    if (!question || busy.current) return
    if (!existing && status === 'unauthorized') { setAuthModal(true); return }
    if (!existing && status === 'online' && !docs.length) {
      setNotice('Upload and index a PDF before asking a question.'); go('upload'); return
    }
    if (!existing && status !== 'online') {
      setNotice(status === 'checking' ? 'The knowledge base is connecting. Try again in a moment.' : 'Connect the FastAPI service to ask questions.'); return
    }
    const id = thread?.id ?? crypto.randomUUID()
    const turn = existing ? { ...existing, error: undefined, reply: undefined } : { id: crypto.randomUUID(), scope, question, topK: prefs.topK }
    if (existing) updateTurn(id, turn)
    else {
      setText('')
      setThreads(old => thread ? old.map(t => t.id === id ? { ...t, updated: Date.now(), turns: [...t.turns, turn] } : t) : [{ id, title: question.slice(0, 66), updated: Date.now(), turns: [turn] }, ...old])
      setThreadId(id); setSourceTurn(undefined); setRank(undefined)
    }
    busy.current = true
    setPending({ thread: id, turn: turn.id })
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort('timeout'), 60000)
    try { updateTurn(id, { ...turn, reply: await api.chat(question, turn.scope, turn.topK, controller.signal) }) }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) { setStatus('unauthorized'); setAuthError('Your access token was rejected. Enter a valid passphrase.'); setAuthModal(true) }
      updateTurn(id, { ...turn, error: e instanceof Error ? e.message : 'The answer could not be generated.' })
    }
    finally { clearTimeout(timeout); busy.current = false; setPending(undefined) }
  }
  function prompt(value: string) { setText(value); input.current?.focus() }
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); setNotice('Answer copied.') }
    catch { setNotice('Clipboard access was blocked. Use Export answer instead.') }
  }
  function exportThread(t: Thread) {
    download(t.title, `# ${t.title}\n\n${t.turns.map(turn => `## Question\n\n${turn.question}\n\n## Answer\n\n${turn.reply?.answer || turn.error || 'No answer'}${turn.reply?.sources.length ? '\n\n### Sources\n\n' + turn.reply.sources.map(s => `- Source ${s.rank}: ${s.file}${s.page ? `, page ${s.page}` : ''}`).join('\n') : ''}`).join('\n\n---\n\n')}`)
  }
  async function commitDialog() {
    if (!dialog || (dialog.action === 'rename' && !dialog.title.trim())) return
    if (dialog.action === 'rename') setThreads(items => items.map(t => t.id === dialog.id ? { ...t, title: dialog.title.trim() } : t))
    else if (dialog.action === 'clear') {
      setThreads(items => items.map(t => t.id === dialog.id ? { ...t, turns: [], updated: Date.now() } : t))
      setSourceTurn(undefined); setRank(undefined); setText('')
    } else if (dialog.action === 'delete-doc') {
      try {
        await api.deleteDocument(dialog.id)
        if (reader?.doc.id === dialog.id) setReader(undefined)
        if (scope === dialog.id) setScope('')
        setNotice(`Deleted ${dialog.title}.`)
        refresh()
      } catch (e) { setNotice(e instanceof Error ? e.message : 'Could not delete document.') }
    } else {
      setThreads(items => items.filter(t => t.id !== dialog.id))
      if (threadId === dialog.id) { setThreadId(undefined); setSourceTurn(undefined); setRank(undefined); setText('') }
    }
    setDialog(undefined)
  }
  async function saveToken() {
    if (authBusy) return
    const trimmed = tokenInput.trim()
    if (!trimmed) {
      setAuthError('Enter your access token passphrase.')
      return
    }
    setAuthBusy(true)
    setAuthError('')
    try {
      await api.verifyAuth(trimmed)
      setApiToken(trimmed)
      setHasToken(true)
      setAuthModal(false)
      refresh()
    } catch (e) {
      setAuthError(e instanceof ApiError && e.status === 401 ? 'Invalid access token. Please try again.' : (e instanceof Error ? e.message : 'Could not verify token.'))
    } finally {
      setAuthBusy(false)
    }
  }
  function clearToken() {
    clearApiToken()
    setTokenInput('')
    setHasToken(false)
    setAuthError('')
    setNotice('Access token cleared from this browser session.')
    refresh()
  }
  function launch() { history.replaceState(null, '', `${location.pathname}${location.search}`); setLanding(false); go('chat') }
  if (landing) return <Landing launch={launch}/>

  const statusLabel = status === 'online' ? 'API online' : status === 'checking' ? 'Checking connection' : status === 'unauthorized' ? 'Locked' : status === 'configuration_error' ? 'Configuration error' : status === 'timeout' ? 'Connection timeout' : status === 'initializing' ? 'Backend initializing' : status === 'degraded' ? 'Degraded service' : 'API offline'
  const statusDotClass = status === 'online' ? 'bg-good' : status === 'checking' ? 'bg-blue-400' : 'bg-warn'
  const canRetry = status !== 'online' && status !== 'checking'

  return <div className="flex h-dvh min-h-0 w-full overflow-hidden bg-canvas text-ink">
    {mobileNav && <button tabIndex={-1} className="fixed inset-0 z-30 bg-slate-950/45 md:hidden" aria-label="Dismiss navigation" onClick={() => setMobileNav(false)}/>}
    <aside ref={navPanel} id="app-navigation" className={`fixed inset-y-0 left-0 z-40 flex w-[238px] shrink-0 flex-col overflow-hidden border-r border-line bg-rail transition-[transform,width] duration-250 md:relative md:z-auto md:translate-x-0 md:visible ${mobileNav ? 'visible translate-x-0' : 'invisible -translate-x-full'} ${sidebar ? 'md:w-[238px]' : 'md:w-[72px]'}`}>
      <div className={`flex min-h-[69px] items-center gap-2.5 ${sidebar ? 'px-4' : 'px-4 md:justify-center md:px-0'}`}>
        <a href="#about" className={`flex min-h-11 min-w-0 items-center gap-2.5 ${sidebar ? '' : 'md:hidden'}`} aria-label="DocuMind AI home"><Brand/></a>
        {!sidebar && <a href="#about" className="hidden min-h-11 items-center md:flex" aria-label="DocuMind AI home"><Mark/></a>}
        <IconButton icon={X} label="Close navigation" className="ml-auto md:hidden" onClick={() => setMobileNav(false)}/>
      </div>
      <div className={`flex min-h-0 flex-1 flex-col overflow-y-auto ${sidebar ? 'px-3' : 'px-3 md:px-2.5'}`}>
        <button className={`${primary} mt-4 mb-5 w-full ${sidebar ? 'justify-start!' : 'justify-start! md:justify-center! md:px-0'}`} aria-label="New Chat" title="New Chat" onClick={() => newChat()}><Plus size={18}/><span className={sidebar ? '' : 'md:hidden'}>New Chat</span></button>
        <nav aria-label="Workspace navigation">
          <p className={`mb-2 px-3 text-xs font-semibold tracking-[.105em] text-muted ${sidebar ? '' : 'md:sr-only'}`}>WORKSPACE</p>
          <div className="space-y-1">{views.map(([id, name, Icon]) => <button key={id} onClick={() => go(id)} aria-label={name} title={name} aria-current={view === id ? 'page' : undefined} className={`flex min-h-11 w-full items-center gap-3 rounded-xl border text-left transition-colors ${view === id ? 'border-blue-200/60 bg-soft font-semibold text-link' : 'border-transparent font-medium text-muted hover:bg-soft hover:text-ink'} ${sidebar ? 'px-3' : 'px-3 md:justify-center md:px-0'}`}><Icon size={18} className="shrink-0" strokeWidth={1.8}/><span className={sidebar ? '' : 'md:hidden'}>{name}</span></button>)}</div>
        </nav>
        <div className={`mt-6 border-t border-line pt-5 ${sidebar ? '' : 'md:hidden'}`}><div className="mb-1 flex items-center gap-2 px-3 text-xs font-semibold tracking-[.105em] text-muted">RECENT CHATS</div>{ordered.slice(0, 4).map(t => <button key={t.id} className="flex min-h-11 w-full items-center gap-2 rounded-xl px-3 text-left text-muted hover:bg-soft hover:text-link" onClick={() => reopen(t)} title={t.title}><MessageSquare size={15} className="shrink-0"/><span className="truncate">{t.title}</span></button>)}{!ordered.length && <p className="px-3 py-2 leading-5 text-muted">No conversations yet</p>}</div>
      </div>
      <div className={`space-y-2 px-3 pt-2 pb-3 ${sidebar ? '' : 'md:px-2.5'}`}>
        <button onClick={canRetry ? retryOrUnlock : () => go('library')} title={canRetry ? (status === 'unauthorized' ? 'Unlock workspace' : 'Retry API connection') : 'Open knowledge base'} aria-label={canRetry ? (status === 'unauthorized' ? 'Unlock workspace' : 'Retry API connection') : 'Open knowledge base'} className={`${card} flex min-h-11 w-full items-center gap-2.5 p-2.5 text-left hover:bg-soft ${sidebar ? '' : 'md:justify-center md:p-0'}`}>
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-soft text-link">{status === 'offline' || status === 'timeout' || status === 'initializing' ? <CloudOff size={16}/> : status === 'unauthorized' ? <KeyRound size={16}/> : <Database size={16}/>}</span><span className={`min-w-0 flex-1 ${sidebar ? '' : 'md:hidden'}`}><span className="block truncate font-semibold">Knowledge Base</span><span className="mt-0.5 flex items-center gap-1.5 text-muted"><span className={`size-1.5 rounded-full ${statusDotClass}`}/>{status === 'checking' ? 'Checking connection…' : status === 'online' ? `${stats?.documents ?? docs.length} indexed PDFs` : status === 'unauthorized' ? 'Token required' : status === 'configuration_error' ? 'API not configured' : status === 'degraded' ? 'Service degraded' : status === 'initializing' ? 'Backend initializing' : status === 'timeout' ? 'Connection timed out' : 'API offline'}</span></span>
        </button>
        <div className="flex items-center justify-between gap-1 border-t border-line pt-2">
          <button className={`flex min-h-11 items-center gap-2 rounded-lg px-2 text-muted hover:bg-soft hover:text-link ${sidebar ? '' : 'md:w-full md:justify-center'}`} aria-label={dark ? 'Switch to light mode' : 'Switch to dark mode'} title={dark ? 'Switch to light mode' : 'Switch to dark mode'} onClick={theme}>{dark ? <Sun size={17}/> : <Moon size={17}/>}<span className={sidebar ? '' : 'md:hidden'}>{dark ? 'Light mode' : 'Dark mode'}</span></button>
          <a className={`grid size-11 place-items-center rounded-xl text-muted hover:bg-soft hover:text-link ${sidebar ? '' : 'md:hidden'}`} title="View GitHub repository" aria-label="View GitHub repository" href={repo} target="_blank" rel="noreferrer"><Github size={18}/></a>
        </div>
      </div>
    </aside>
    <div className="flex min-w-0 flex-1 flex-col" ref={middle}>
      <header className="flex min-h-[69px] shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-line bg-surface px-3 py-2 sm:px-4">
        <div className="flex min-w-0 flex-1 items-center gap-2"><button ref={navToggle} onClick={() => setMobileNav(true)} aria-label="Open navigation" aria-expanded={mobileNav} aria-controls="app-navigation" className="grid size-11 shrink-0 place-items-center rounded-xl text-muted hover:bg-soft md:hidden"><Menu size={20}/></button>
          <IconButton className="hidden md:inline-grid" icon={sidebar ? PanelLeftClose : PanelLeftOpen} aria-expanded={sidebar} aria-controls="app-navigation" label={sidebar ? 'Collapse navigation' : 'Expand navigation'} onClick={() => setSidebar(!sidebar)}/>
          <span className="hidden h-5 w-px bg-line sm:block"/><span className="hidden whitespace-nowrap font-medium text-muted xl:block">Workspace</span><ChevronRight size={15} className="hidden shrink-0 text-muted xl:block"/>
          <span className="min-w-0 truncate font-display text-base font-extrabold" title={view === 'chat' ? thread?.title || 'New Chat' : views.find(v => v[0] === view)?.[1]}>{view === 'chat' ? thread?.title || 'New Chat' : views.find(v => v[0] === view)?.[1]}</span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <button onClick={canRetry ? retryOrUnlock : () => go('library')} title={canRetry ? (status === 'unauthorized' ? 'Unlock workspace' : 'Retry API connection') : 'Open knowledge base'} className="hidden min-h-11 items-center gap-1.5 rounded-xl px-2 font-medium whitespace-nowrap text-muted hover:bg-soft min-[1320px]:inline-flex"><span className={`size-2 rounded-full ${statusDotClass}`}/>{statusLabel}</button>
          <div className="hidden w-[150px] sm:block">{view === 'chat' && <Scope docs={docs} value={scope} set={setScope}/>}</div>
          <IconButton className="md:hidden" icon={dark ? Sun : Moon} label={dark ? 'Switch to light mode' : 'Switch to dark mode'} onClick={theme}/>
          {view === 'chat' && <button ref={evidenceToggle} aria-label={evidence ? 'Hide source evidence' : 'Show source evidence'} title={evidence ? 'Hide source evidence' : 'Show source evidence'} aria-expanded={evidence} aria-controls="source-panel" onClick={() => { setReader(undefined); setEvidence(!evidence) }} className={`grid size-11 shrink-0 place-items-center rounded-xl border transition-colors ${evidence ? 'border-blue-200/70 bg-soft text-link' : 'border-line text-muted hover:bg-soft'}`}><PanelRight size={18}/></button>}
        </div>
        {view === 'chat' && <div className="w-full pb-1 sm:hidden"><Scope docs={docs} value={scope} set={setScope}/></div>}
      </header>
      {view === 'chat' ? <main className="flex min-h-0 flex-1 flex-col" aria-label="Conversation">
        {thread?.turns.length ? <Messages key={thread.id} thread={thread} pending={pending?.thread === thread.id ? pending.turn : undefined} compact={prefs.compact} show={show} retry={turn => void ask(turn)} copy={value => void copy(value)} download={value => download('DocuMind answer', value)}/> : <div className="min-h-0 flex-1 overflow-y-auto"><Welcome hasDocs={docs.length > 0} prompt={prompt} upload={() => go('upload')}/></div>}
        <Composer text={text} setText={setText} input={input} send={() => void ask()} upload={() => go('upload')} busy={!!pending} hasDocs={docs.length > 0} state={status}/>
      </main> : <main className="min-h-0 flex-1 overflow-y-auto"><Fade key={view} className="mx-auto max-w-[1140px] px-4 py-7 sm:px-8 sm:py-9">
        {view === 'library' && <Library docs={docs} stats={stats} state={status} upload={() => go('upload')} open={openDoc} chat={d => newChat(d.id)} retry={retryOrUnlock} remove={d => setDialog({ action: 'delete-doc', id: d.id, title: d.filename })}/>}
        {view === 'upload' && <Upload refresh={refresh} chat={() => go('chat')} state={status} retry={retryOrUnlock}/>}
        {view === 'history' && <><div className="flex flex-wrap items-start justify-between gap-3"><div><h1 className="text-3xl font-extrabold tracking-tight">Chat History</h1><p className="mt-2 text-muted">Conversations are stored in this browser. Each question is answered independently.</p></div><button onClick={() => newChat()} className={primary}><Plus size={17}/> New Chat</button></div>
          <label className={`${field} mt-6 flex items-center gap-2`}><Search size={18} className="text-muted"/><input type="search" value={search} onChange={e => setSearch(e.target.value)} className="min-w-0 flex-1 py-2" placeholder="Search conversations…" aria-label="Search conversations"/></label>
          <div className="mt-4 space-y-2">{ordered.filter(t => `${t.title} ${t.turns.map(turn => turn.question).join(' ')}`.toLowerCase().includes(search.toLowerCase())).map(t => <article className={`${card} flex flex-wrap items-center gap-2 p-3`} key={t.id}><button className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-lg text-left hover:text-link" onClick={() => reopen(t)}><span className="grid size-10 shrink-0 place-items-center rounded-xl bg-soft text-link"><MessageSquare size={18}/></span><span className="min-w-0"><span className="block break-words font-semibold">{t.title}</span><span className="block text-muted">{dateLabel(t.updated)} · {t.turns.length} {t.turns.length === 1 ? 'question' : 'questions'}</span></span></button><div className="flex items-center"><IconButton icon={Pencil} label={`Rename ${t.title}`} onClick={() => setDialog({ action: 'rename', id: t.id, title: t.title })}/><IconButton icon={ArrowDownToLine} label={`Export ${t.title}`} onClick={() => exportThread(t)}/><IconButton icon={Trash2} label={`Delete ${t.title}`} disabled={pending?.thread === t.id} onClick={() => setDialog({ action: 'delete', id: t.id, title: t.title })}/></div></article>)}</div>
          {!ordered.some(t => `${t.title} ${t.turns.map(turn => turn.question).join(' ')}`.toLowerCase().includes(search.toLowerCase())) && <div className={`${card} mt-3 grid justify-items-center gap-3 p-10 text-center text-muted`}><Clock3 size={26} className="text-link"/>{search ? 'No matching conversations.' : 'Start a chat to see your conversations here.'}</div>}
          {thread?.turns.length ? <button className={`${outline} mt-5 text-danger`} disabled={pending?.thread === thread.id} onClick={() => setDialog({ action: 'clear', id: thread.id, title: thread.title })}><Trash2 size={16}/> Clear current chat</button> : null}
        </>}
        {view === 'settings' && <><h1 className="text-3xl font-extrabold tracking-tight">Settings</h1><p className="mt-2 text-muted">Preferences apply to this browser.</p>
          <section className={`${card} mt-6 space-y-5 p-5`}><div><h2 className="text-lg font-extrabold">Appearance</h2><fieldset className="mt-3 flex flex-wrap gap-2"><legend className="sr-only">Color theme</legend>{(['light', 'dark', 'system'] as const).map(theme => <label className={`${outline} capitalize ${prefs.theme === theme ? 'bg-soft! text-link' : ''}`} key={theme}><input type="radio" name="theme" value={theme} checked={prefs.theme === theme} onChange={() => setPrefs(p => ({ ...p, theme }))} className="accent-primary"/>{theme}</label>)}</fieldset></div><label className="flex min-h-11 items-center gap-2"><input type="checkbox" className="size-4 accent-primary" checked={prefs.compact} onChange={e => setPrefs(p => ({ ...p, compact: e.target.checked }))}/> Compact chat spacing</label></section>
          <section className={`${card} mt-4 space-y-4 p-5`}><h2 className="text-lg font-extrabold">API Access</h2><p className="text-muted">If the backend has <code>DOCUMIND_API_TOKEN</code> enabled, enter the passphrase here (stored only in this browser tab session).</p><div className="flex flex-wrap gap-2"><button className={outline} onClick={() => { setTokenInput(getApiToken()); setAuthError(''); setAuthModal(true) }}><KeyRound size={16}/> {hasToken ? 'Update access token' : 'Set access token'}</button>{hasToken && <button className={`${outline} text-danger`} onClick={clearToken}>Clear token</button>}</div></section>
          <section className={`${card} mt-4 space-y-4 p-5`}><h2 className="text-lg font-extrabold">Retrieval preferences</h2><div className="max-w-sm space-y-2"><p className="font-semibold">Default search scope</p><Scope docs={docs} value={prefs.scope} set={scope => setPrefs(p => ({ ...p, scope }))} label="Default document search scope"/></div><label className="flex flex-wrap items-center gap-2 font-semibold">Top K chunks <select className={field} value={prefs.topK} onChange={e => setPrefs(p => ({ ...p, topK: Number(e.target.value) }))}>{Array.from({ length: 20 }, (_, i) => <option key={i + 1}>{i + 1}</option>)}</select></label><p className="text-muted">Hybrid semantic and BM25 retrieval · ChromaDB · {stats?.embedding_model || 'all-MiniLM-L6-v2'} · Gemini</p></section>
          <a href="#about" className={`${outline} mt-4`}>About DocuMind AI <ArrowUpRight size={16}/></a>
        </>}
      </Fade></main>}
    </div>
    {showRight && <><button tabIndex={-1} aria-label="Dismiss side panel" className="fixed inset-0 z-40 bg-slate-950/45 lg:hidden" onClick={() => reader ? setReader(undefined) : setEvidence(false)}/><aside id="source-panel" aria-label={reader ? 'PDF reader' : 'Source evidence'} ref={evidencePanel} className={`fixed inset-x-0 bottom-0 z-50 flex h-[78dvh] min-h-0 shrink-0 flex-col overflow-hidden rounded-t-2xl border-l border-line bg-surface shadow-xl lg:relative lg:inset-auto lg:z-auto lg:h-full lg:rounded-none lg:shadow-none ${reader ? 'lg:w-[39%] lg:min-w-[310px] lg:max-w-[680px]' : 'lg:w-[284px] xl:w-[306px]'}`}>
      {reader ? <Suspense fallback={<p role="status" className="p-4 text-muted">Opening PDF reader…</p>}><Reader key={`${reader.doc.id}-${reader.page}`} document={reader.doc} initialPage={reader.page} close={() => setReader(undefined)}/></Suspense> : <Evidence close={() => setEvidence(false)} turn={latest} rank={rank} select={setRank} documents={docs} scope={scope} topK={prefs.topK} model={stats?.embedding_model} open={openDoc}/>}
    </aside></>}
    {dialog && <Modal title={dialog.action === 'rename' ? 'Rename conversation' : dialog.action === 'clear' ? 'Clear current chat?' : dialog.action === 'delete-doc' ? `Delete ${dialog.title}?` : 'Delete conversation?'} close={() => setDialog(undefined)}><form onSubmit={e => { e.preventDefault(); void commitDialog() }} className="space-y-4">
      {dialog.action === 'rename' ? <label className="block space-y-2"><span className="font-semibold">Conversation title</span><input className={`${field} block w-full`} autoFocus maxLength={100} required value={dialog.title} onChange={e => setDialog({ ...dialog, title: e.target.value })}/></label> : dialog.action === 'delete-doc' ? <p className="leading-6 text-muted">This permanently deletes the PDF file and all indexed chunks from the knowledge base.</p> : <p className="leading-6 text-muted">This removes messages from this browser. Your indexed PDFs will not be affected.</p>}
      <div className="flex justify-end gap-2"><button type="button" className={outline} onClick={() => setDialog(undefined)}>Cancel</button><button className={primary} type="submit">{dialog.action === 'rename' ? 'Save title' : dialog.action === 'clear' ? 'Clear messages' : dialog.action === 'delete-doc' ? 'Delete PDF' : 'Delete chat'}</button></div>
    </form></Modal>}
    {authModal && <Modal title="Unlock DocuMind AI" close={() => { setAuthError(''); setAuthModal(false) }}><form onSubmit={e => { e.preventDefault(); void saveToken() }} className="space-y-4">
      <label className="block space-y-2"><span className="font-semibold">API Access Token</span><input className={`${field} block w-full`} type="password" autoFocus autoComplete="off" value={tokenInput} onChange={e => { setTokenInput(e.target.value); if (authError) setAuthError('') }} placeholder="Enter demo passphrase"/></label>
      {authError && <p className="text-danger" role="alert">{authError}</p>}
      <p className="text-muted">Stored only in sessionStorage for this browser tab and sent in the Authorization header.</p>
      <div className="flex justify-end gap-2"><button type="button" className={outline} disabled={authBusy} onClick={() => { setAuthError(''); setAuthModal(false) }}>Cancel</button><button className={primary} type="submit" disabled={authBusy}>{authBusy ? 'Verifying…' : 'Unlock'}</button></div>
    </form></Modal>}
    {notice && <div role="status" className="fixed inset-x-4 bottom-4 z-[60] mx-auto flex max-w-md items-center justify-between gap-2 rounded-xl border border-line bg-surface p-2 pl-4 font-medium shadow-xl"><span>{notice}</span><IconButton icon={X} label="Dismiss notification" onClick={() => setNotice('')}/></div>}
  </div>
}
