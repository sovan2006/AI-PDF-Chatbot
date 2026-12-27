import { Auth0Provider, useAuth0 } from '@auth0/auth0-react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowRight, ArrowUpRight, BookOpen, ChevronDown, ChevronRight, ChevronsUpDown, CircleHelp, Ellipsis, FileText, FolderOpen, LayoutDashboard, Menu, MessageSquare, Moon, PanelLeftClose, PanelLeftOpen, PanelRightOpen, Plus, Search, Settings, Sun, Upload, Users, X } from 'lucide-react'
import { createContext, lazy, Suspense, useContext, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { createBrowserRouter, Link, NavLink, Outlet, RouterProvider, useLocation, useNavigate } from 'react-router'
import { ApiError, authConfig, authConfigured, authSessionResponse, createApi, demoMode } from './api'
import { demoConversations, demoDocuments, resolveDemo, type Conversation, type DocumentRecord, type Language, type Turn } from './domain'
import { Library, Upload as UploadForm } from './Library'
import { ConversationView, Evidence } from './Research'
import { action, Brand, Dialog, field, FileIcon, IconButton, outline, primary } from './ui'

const PdfReader = lazy(() => import('./PdfReader'))
const ConnectedWorkspaceShell = lazy(() => import('./ConnectedWorkspaceShell'))
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
type Theme = 'light' | 'dark' | 'system'
const ThemeContext = createContext<{theme: Theme; dark: boolean; setTheme: (value: Theme) => void}>({theme:'light', dark:false, setTheme:() => {}})
function ThemeRoot() {
  const [theme, setTheme] = useState<Theme>('system')
  const [system, setSystem] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches)
  useEffect(() => { const mq = matchMedia('(prefers-color-scheme: dark)'); const update = (e: MediaQueryListEvent) => setSystem(e.matches); mq.addEventListener('change', update); return () => mq.removeEventListener('change', update) }, [])
  const dark = theme === 'dark' || (theme === 'system' && system)
  useEffect(() => { document.documentElement.dataset.theme = dark ? 'dark' : 'light' }, [dark])
  return <ThemeContext.Provider value={{theme, dark, setTheme}}><Outlet/></ThemeContext.Provider>
}
function ThemeButton() {
  const {dark,setTheme} = useContext(ThemeContext)
  return <IconButton label={dark ? 'Switch to light theme' : 'Switch to dark theme'} onClick={() => setTheme(dark ? 'light' : 'dark')}>{dark ? <Sun size={18}/> : <Moon size={18}/>}</IconButton>
}
const navItems = [
  { title: 'Overview', to: '/app/overview', Icon: LayoutDashboard },
  { title: 'Documents', to: '/app/documents', Icon: FolderOpen },
  { title: 'Conversations', to: '/app/conversations', Icon: MessageSquare },
  { title: 'Members', to: '/app/members', Icon: Users },
  { title: 'Settings', to: '/app/settings', Icon: Settings },
]
type Modal = { type: 'scope' | 'upload' | 'workspace' | 'search' | 'evidence' | 'help' } | {type:'reader'; doc:DocumentRecord; page:number} | {type:'document'; doc:DocumentRecord} | {type:'removeDoc'; doc:DocumentRecord} | {type:'manage' | 'rename' | 'removeConversation'; conversation:Conversation}

function Shell() {
  const {pathname} = useLocation()
  const id = /^\/app\/conversations\/([^/]+)\/?$/.exec(pathname)?.[1]
  const navigate = useNavigate()
  const [docs, setDocs] = useState(demoDocuments)
  const [conversations, setConversations] = useState(demoConversations)
  const [scopes, setScopes] = useState<Record<string,string[]>>({learning:['ml']})
  const [citation, setCitation] = useState<{ turnId: string; id: number }>({turnId:'example', id:1})
  const [rail, setRail] = useState(false)
  const [mobile, setMobile] = useState(false)
  const [history, setHistory] = useState(true)
  const [showEvidence, setShowEvidence] = useState(true)
  const [modal, setModal] = useState<Modal>()
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [historyPage, setHistoryPage] = useState(1)
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  const pending = useRef(new Set<string>())
  const active = pathname === '/' ? conversations.find(c => c.id === 'learning') : conversations.find(c => c.id === id)
  const selectedTurn = active?.turns.find(t => t.id === citation.turnId && t.status === 'answered')
  const source = selectedTurn?.citations.find(c => c.id === citation.id)
  const sourceDoc = docs.find(d => d.id === source?.documentId)
  const scope = active ? scopes[active.id] ?? [] : []
  const sorted = [...conversations].sort((a,b) => b.updated.localeCompare(a.updated))
  const pageName = navItems.find(n => pathname.startsWith(n.to))?.title ?? 'Workspace'
  const close = () => setModal(undefined)
  useEffect(() => { setMobile(false) }, [pathname])
  useEffect(() => () => { timers.current.forEach(clearTimeout); timers.current.clear(); pending.current.clear() }, [])
  useEffect(() => { if (!notice) return; const timer = setTimeout(() => setNotice(''), 3500); return () => clearTimeout(timer) }, [notice])
  const openReader = (doc: DocumentRecord, page = 1) => setModal({type:'reader', doc, page})
  const openConversation = (conversation: Conversation) => navigate(`/app/conversations/${conversation.id}`)
  const newConversation = (doc?: DocumentRecord) => {
    const date = new Date().toISOString()
    const conversation: Conversation = {id:crypto.randomUUID(), title:'Untitled conversation', turns:[], created:date, updated:date}
    setConversations(previous => [conversation, ...previous])
    if (doc) setScopes(previous => ({...previous, [conversation.id]:[doc.id]}))
    setMobile(false); close(); openConversation(conversation)
  }
  const openScope = () => setModal({type:'scope'})
  const setScope = (next: string[]) => { if (active) setScopes(previous => ({...previous,[active.id]:next})) }
  const pick = (turn: Turn, citationId: number) => {
    setCitation({turnId:turn.id,id:citationId}); setShowEvidence(true)
    if (!matchMedia('(min-width: 1100px)').matches) setModal({type:'evidence'})
  }
  const submit = (question: string, language: Language, sourceScope = scope) => {
    if (!active || pending.current.has(active.id) || !question.trim() || question.length > 4000 || sourceScope.length > 50) return
    const id = active.id
    const turn: Turn = {id:crypto.randomUUID(), question, status:'processing', citations:[], scope:sourceScope, language}
    pending.current.add(id)
    setConversations(previous => previous.map(c => c.id === id ? {...c, title:c.turns.length === 0 && c.title === 'Untitled conversation' ? (question.length > 48 ? question.slice(0,47) + '…' : question) : c.title, updated:new Date().toISOString(), turns:[...c.turns,turn]} : c))
    timers.current.set(id, setTimeout(() => {
      pending.current.delete(id); timers.current.delete(id)
      const result = resolveDemo(turn)
      const safe = result.citations.some(s => !docs.some(d => d.id === s.documentId)) ? {...result, status:'insufficient_evidence' as const, citations:[], answer:undefined} : result
      setConversations(previous => previous.map(c => c.id === id ? {...c, turns:c.turns.map(t => t.id === turn.id && t.status === 'processing' ? safe : t)} : c))
    }, 650))
  }
  const removeDocument = (doc: DocumentRecord) => {
    setDocs(prev => prev.filter(d => d.id !== doc.id))
    setScopes(prev => Object.fromEntries(Object.entries(prev).map(([key, value]) => [key, value.filter(id => id !== doc.id)])))
    setConversations(prev => prev.map(c => ({...c, turns:c.turns.map(t => t.citations.some(s => s.documentId === doc.id) || t.status === 'processing' ? {...t, status:'redacted', answer:undefined, citations:[]} : t)})))
    close(); setNotice('Document removed from this demo.')
  }
  const sidebar = (compact: boolean) => <div className={`flex h-full min-h-0 flex-col ${compact ? 'px-2' : 'px-3.5'}`}>
    <div className={`flex h-[65px] shrink-0 items-center ${compact ? 'justify-center' : 'justify-between gap-1 px-1'}`}><Brand mark={compact}/>{!compact && <IconButton label={mobile ? 'Close navigation' : 'Collapse navigation'} onClick={() => mobile ? setMobile(false) : setRail(true)}>{mobile ? <X size={18}/> : <PanelLeftClose size={17}/>}</IconButton>}</div>
    {compact && <IconButton label="Expand navigation" onClick={() => setRail(false)} className="mx-auto mb-2"><PanelLeftOpen size={17}/></IconButton>}
    <button aria-label="Switch workspace" onClick={() => { setMobile(false); setModal({type:'workspace'}) }} className={`mb-3.5 flex min-h-12 items-center rounded-xl border border-line bg-paper text-left hover:border-accent/45 ${compact ? 'mx-auto w-11 justify-center' : 'w-full gap-2.5 px-2.5'}`}><span className="grid size-7 shrink-0 place-items-center rounded-lg bg-[#e9dfcd] font-display text-sm font-extrabold text-[#664a2f]">R</span>{!compact && <><span className="min-w-0 flex-1 truncate font-semibold">Research workspace</span><ChevronsUpDown size={15} className="shrink-0 text-muted"/></>}</button>
    <button aria-label="New conversation" onClick={() => newConversation()} className={`${primary} mb-5 ${compact ? 'mx-auto w-11 px-0' : 'w-full justify-start'}`}><Plus size={18}/>{!compact && 'New conversation'}</button>
    {!compact && <div className="mb-1.5 px-2.5 font-mono text-xs font-medium tracking-[.12em] text-muted uppercase">Workspace</div>}
    <nav aria-label="Workspace navigation" className="space-y-0.5">{navItems.map(({title,to,Icon}) => {
      const current = pathname.startsWith(to) || (title === 'Conversations' && pathname === '/')
      return <NavLink key={to} to={to} aria-label={title} title={compact ? title : undefined} className={`flex min-h-11 items-center gap-2.5 rounded-lg ${compact ? 'justify-center' : 'px-2.5'} ${current ? 'bg-[#eae5dd] font-semibold text-[#413329] dark:bg-tint dark:text-accent' : 'text-muted hover:bg-line hover:text-ink'}`} style={current ? {background:'var(--tint)',color:'var(--accent)'} : undefined}><Icon size={17} strokeWidth={1.8}/>{!compact && title}</NavLink>
    })}</nav>
    {!compact && <div className="mt-5 min-h-0 flex-1 overflow-auto border-t border-line pt-2 [scrollbar-width:thin]">
      <div className="flex items-center justify-between"><button aria-expanded={history} onClick={() => setHistory(!history)} className="flex min-h-11 items-center gap-1.5 rounded-md px-2.5 font-mono text-xs font-medium tracking-[.09em] text-muted uppercase">{history ? <ChevronDown size={14}/> : <ChevronRight size={14}/>} Recent chats</button><IconButton label="Search conversations" onClick={() => { setMobile(false); setDraft(''); setModal({type:'search'}) }}><Search size={15}/></IconButton></div>
      {history && <ul>{sorted.slice(0,6).map(c => <li key={c.id}><Link aria-current={active?.id === c.id ? 'page' : undefined} to={`/app/conversations/${c.id}`} className={`flex min-h-11 items-center gap-2.5 rounded-lg px-2.5 ${active?.id === c.id ? 'bg-paper font-semibold text-ink ring-1 ring-line ring-inset' : 'text-muted hover:bg-line'}`}><span className={`size-1.5 shrink-0 rounded-full ${active?.id === c.id ? 'bg-accent' : 'bg-muted/55'}`}/><span className="truncate">{c.title}</span></Link></li>)}</ul>}
    </div>}
    <div className={`mt-auto shrink-0 border-t border-line pt-3 pb-3 ${compact ? 'grid justify-items-center' : ''}`}>
      {!compact && <button onClick={() => { setMobile(false); setModal({type:'help'}) }} className={`${action} mb-1 w-full justify-start text-muted`}><CircleHelp size={17}/> Help &amp; feedback</button>}
      <Link to="/app/settings/profile" aria-label="Demo account profile" className={`flex min-h-11 items-center gap-2.5 rounded-lg hover:bg-line ${compact ? 'justify-center' : 'px-1.5'}`}><span className="grid size-8 shrink-0 place-items-center rounded-full bg-[#e8dfd4] text-xs font-bold text-[#664935]">DR</span>{!compact && <><span className="min-w-0 flex-1"><span className="block truncate font-semibold">Demo Researcher</span><span className="block text-sm text-muted">Local preview</span></span><Ellipsis size={17} className="text-muted"/></>}</Link>
    </div>
  </div>
  const evidence = (dismiss: () => void) => <Evidence item={source} doc={sourceDoc} sources={selectedTurn?.citations ?? []} select={next => setCitation(prev => ({...prev,id:next}))} close={dismiss} open={openReader}/>
  const manage = (c: Conversation) => setModal({type:'manage', conversation:c})
  const heading = (title: string, description: string, buttons?: ReactNode) => <div className="mb-7 flex flex-wrap items-end justify-between gap-4"><div><p className="mb-2 font-mono text-xs tracking-[.13em] text-accent uppercase">Research workspace</p><h1 className="font-display text-4xl font-extrabold tracking-[-.05em]">{title}</h1><p className="mt-2 max-w-xl leading-6 text-muted">{description}</p></div>{buttons}</div>
  const toUpload = () => setModal({type:'upload'})
  const uploadButton = <button className={primary} onClick={toUpload}><Upload size={17}/> Upload PDF</button>
  const conversationRows = (items: Conversation[]) => items.length ? <ul className="divide-y divide-line rounded-xl border border-line bg-paper">{items.map(c => <li key={c.id} className="flex items-center gap-2 px-3 py-1.5"><MessageSquare size={17} className="shrink-0 text-accent"/><Link to={`/app/conversations/${c.id}`} className="flex min-h-12 min-w-0 flex-1 flex-col justify-center gap-0.5 px-1 hover:text-accent"><span className="truncate font-semibold">{c.title}</span><span className="text-sm text-muted">Updated {new Date(c.updated).toLocaleDateString()} · Created {new Date(c.created).toLocaleDateString()}</span></Link><IconButton label={`Manage ${c.title}`} onClick={() => manage(c)}><Ellipsis size={18}/></IconButton></li>)}</ul> : <p className="rounded-xl border border-line p-5 text-muted">No conversations found.</p>
  const isConversation = !!active
  return <div className="flex h-dvh min-h-0 w-full overflow-hidden">
    <aside className={`hidden h-full shrink-0 border-r border-line bg-rail transition-[width] duration-200 lg:block ${rail ? 'w-[68px]' : 'w-[244px] xl:w-[250px]'}`} aria-label="Workspace sidebar">{sidebar(rail)}</aside>
    {mobile && <Dialog title="Workspace navigation" onClose={() => setMobile(false)}><div className="h-[min(72dvh,720px)] bg-rail">{sidebar(false)}</div></Dialog>}
    <div className="flex min-w-0 flex-1 flex-col">
      <header className="flex h-[65px] shrink-0 items-center justify-between gap-2 border-b border-line bg-canvas px-2 sm:px-5 xl:px-7">
        <div className="flex min-w-0 items-center gap-1 sm:gap-2"><IconButton label="Open navigation" className="lg:hidden" onClick={() => setMobile(true)}><Menu size={20}/></IconButton><nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-sm"><Link className="hidden min-h-11 shrink-0 items-center text-muted hover:text-accent sm:flex" to="/app/overview">Workspace</Link><ChevronRight size={14} className="hidden shrink-0 text-muted sm:block"/><Link to={isConversation ? '/app/conversations' : pathname} className={`flex min-h-11 items-center truncate ${isConversation ? 'text-muted hover:text-accent' : 'font-semibold'}`}>{isConversation ? 'Conversations' : pageName}</Link>{active && <><ChevronRight size={14} className="hidden shrink-0 text-muted md:block"/><span className="hidden truncate font-semibold md:inline">{active.title}</span></>}</nav></div>
        <div className="flex shrink-0 items-center gap-0.5 sm:gap-1.5"><span className="mr-1 hidden items-center gap-1.5 rounded-full border border-line bg-paper px-2.5 py-1.5 font-mono text-xs text-muted sm:flex"><span className="size-1.5 rounded-full bg-accent"/> Demo workspace</span><ThemeButton/>{active && <><IconButton label="Show source evidence" pressed={showEvidence} onClick={() => matchMedia('(min-width: 1100px)').matches ? setShowEvidence(!showEvidence) : setModal({type:'evidence'})}><PanelRightOpen size={18}/></IconButton><IconButton label="Conversation actions" onClick={() => manage(active)}><Ellipsis size={19}/></IconButton></>}</div>
      </header>
      {active ? <div className="flex min-h-0 flex-1">
        <ConversationView key={active.id} conversation={active} docs={docs} scope={scope} setScope={setScope} selected={citation} select={pick} send={submit} retry={turn => submit(turn.question, turn.language ?? 'auto', turn.scope)} openScope={openScope}/>
        {showEvidence && <aside className="hidden w-[326px] shrink-0 border-l border-line min-[1100px]:block xl:w-[352px] 2xl:w-[385px]" aria-label="Evidence panel">{evidence(() => setShowEvidence(false))}</aside>}
      </div> : <main className="min-h-0 flex-1 overflow-auto"><div className="mx-auto max-w-6xl px-4 py-8 sm:px-8 sm:py-10">
        {pathname === '/app/documents' ? <>{heading('Document library','Browse your sample sources and PDFs added locally during this session.',uploadButton)}<Library docs={docs} open={doc => setModal({type:'document',doc})} ask={newConversation} remove={doc => setModal({type:'removeDoc',doc})} upload={toUpload}/></>
        : pathname === '/app/conversations' ? <>{heading('Conversation history','Review questions and sources from this demo session.',<button className={primary} onClick={() => newConversation()}><Plus size={17}/> New conversation</button>)}{conversationRows(sorted.slice(0, historyPage * 8))}{historyPage * 8 < sorted.length && <button className={`${outline} mt-4`} onClick={() => setHistoryPage(historyPage + 1)}>Load more</button>}</>
        : pathname === '/app/overview' || pathname === '/app' || pathname === '/app/welcome' ? <>{heading(pathname === '/app/welcome' ? 'Welcome to DocuMind AI' : 'Workspace overview','Your documents. Deeper understanding. Explore the library or start a source-grounded conversation.',uploadButton)}
          <div className="mb-8 grid gap-3 sm:grid-cols-3">{[[docs.length, 'Documents'],[docs.filter(d=>!d.file).length,'Available samples'],[conversations.length,'Conversations']].map(([value,label]) => <div key={label} className="rounded-xl border border-line bg-paper p-5"><div className="font-display text-3xl font-extrabold">{value}</div><div className="mt-1 text-muted">{label}</div></div>)}</div>
          <div className="grid gap-7 xl:grid-cols-2"><section><div className="mb-3 flex items-center justify-between"><h2 className="font-display text-xl font-extrabold">Recent documents</h2><Link to="/app/documents" className={`${action} text-accent`}>Browse library <ArrowUpRight size={15}/></Link></div><div className="space-y-2">{docs.slice(0,4).map(doc => <button onClick={() => setModal({type:'document',doc})} className={`${outline} w-full justify-start text-left`} key={doc.id}><FileText size={17} className="shrink-0 text-accent"/>{doc.name}</button>)}</div></section><section><div className="mb-3 flex items-center justify-between"><h2 className="font-display text-xl font-extrabold">Recent conversations</h2><button className={`${action} text-accent`} onClick={() => newConversation()}>Start conversation <ArrowRight size={15}/></button></div>{conversationRows(sorted.slice(0,4))}</section></div></>
        : pathname === '/app/members' ? <>{heading('Workspace members','Role management is not connected in this design preview.')}<div className="flex items-center gap-3 rounded-xl border border-line bg-paper p-4"><span className="grid size-10 place-items-center rounded-full bg-tint font-bold text-accent">DR</span><div><strong>Demo Researcher</strong><p className="text-muted">Sample workspace identity</p></div><span className="ml-auto rounded-md bg-rail px-2 py-1 font-mono text-xs">Owner · sample</span></div></>
        : pathname.startsWith('/app/settings') ? <SettingsView profile={pathname.endsWith('/profile')}/>
        : <Status title="Conversation not found" detail="This conversation may have been removed from the local demo." to="/app/conversations" label="Back to conversations"/>}
      </div></main>}
    </div>
    {modal?.type === 'scope' && <Dialog title="Select document scope" onClose={close}><div className="space-y-1 p-4"><p className="mb-3 text-muted">No selection searches all available sample sources.</p>{docs.filter(d => !d.file).map(doc => <label key={doc.id} className="flex min-h-11 items-center gap-2 rounded-lg px-2 hover:bg-rail"><input className="size-4 accent-[#a44024]" type="checkbox" checked={scope.includes(doc.id)} onChange={e => setScope(e.target.checked ? [...scope,doc.id].slice(0,50) : scope.filter(item => item !== doc.id))}/>{doc.name}</label>)}<button className={`${primary} mt-3`} onClick={close}>Done</button></div></Dialog>}
    {modal?.type === 'upload' && <Dialog title="Upload a PDF" onClose={close}><UploadForm cancel={close} add={file => { setDocs(prev => [{id:crypto.randomUUID(), file, name:file.name, uploaded:new Date().toISOString(), size:file.size < 1024 * 1024 ? `${Math.max(1,Math.round(file.size/1024))} KB` : `${(file.size/(1024*1024)).toFixed(1)} MB`}, ...prev]); close(); navigate('/app/documents'); setNotice('PDF added to the local library.') }}/></Dialog>}
    {modal?.type === 'reader' && <Dialog title={modal.doc.name} onClose={close} wide><Suspense fallback={<p className="p-8 text-muted" role="status">Loading PDF reader…</p>}><PdfReader key={`${modal.doc.id}-${modal.page}`} doc={modal.doc} initialPage={modal.page}/></Suspense></Dialog>}
    {modal?.type === 'document' && <Dialog title="Document details" onClose={close}><div className="space-y-4 p-5"><div className="flex items-center gap-3"><FileIcon/><div className="min-w-0"><h3 className="font-semibold break-words">{modal.doc.name}</h3><p className="text-muted">{modal.doc.size} · {modal.doc.file ? 'Local preview only' : `${modal.doc.pages} pages`}</p></div></div><div className="flex flex-wrap gap-2"><button className={primary} onClick={() => openReader(modal.doc)}>Open PDF <ArrowUpRight size={16}/></button>{!modal.doc.file && <button className={outline} onClick={() => newConversation(modal.doc)}>Ask about this PDF</button>}</div></div></Dialog>}
    {modal?.type === 'removeDoc' && <Dialog title="Remove document?" onClose={close}><div className="space-y-4 p-5"><p className="leading-6">Remove <strong>{modal.doc.name}</strong> from this session? Answers that cite it will be redacted.</p><div className="flex justify-end gap-2"><button className={outline} onClick={close}>Cancel</button><button className={primary} onClick={() => removeDocument(modal.doc)}>Remove document</button></div></div></Dialog>}
    {modal?.type === 'workspace' && <Dialog title="Select a workspace" onClose={close}><div className="p-5"><p className="mb-3 text-muted">One sample workspace is available in this preview.</p><button className={`${outline} w-full justify-start`} onClick={() => { close(); navigate('/app/overview') }}><BookOpen size={17}/> Research workspace <span className="ml-auto text-accent">Demo</span></button></div></Dialog>}
    {modal?.type === 'search' && <Dialog title="Search conversations" onClose={close}><div className="space-y-3 p-4"><input autoFocus type="search" aria-label="Conversation title" placeholder="Search by title" className={field} value={draft} onChange={e => setDraft(e.target.value)}/><div className="max-h-[55dvh] overflow-auto">{sorted.filter(c => c.title.toLowerCase().includes(draft.toLowerCase())).map(c => <Link onClick={close} key={c.id} to={`/app/conversations/${c.id}`} className={`${action} flex justify-start`}><MessageSquare size={16}/> {c.title}</Link>)}{!sorted.some(c => c.title.toLowerCase().includes(draft.toLowerCase())) && <p className="p-2 text-muted">No conversations found.</p>}</div></div></Dialog>}
    {modal?.type === 'manage' && <Dialog title={modal.conversation.title} onClose={close}><div className="flex flex-wrap gap-2 p-5"><button className={outline} onClick={() => { setDraft(modal.conversation.title); setModal({...modal,type:'rename'}) }}>Rename conversation</button><button className={`${outline} text-accent`} onClick={() => setModal({...modal,type:'removeConversation'})}>Delete conversation</button></div></Dialog>}
    {modal?.type === 'rename' && <Dialog title="Rename conversation" onClose={close}><form className="space-y-3 p-5" onSubmit={(e:FormEvent) => { e.preventDefault(); if (!draft.trim()) return; setConversations(prev => prev.map(c => c.id === modal.conversation.id ? {...c,title:draft.trim(),updated:new Date().toISOString()} : c)); close(); setNotice('Conversation renamed.') }}><label className="block font-semibold">Title<input autoFocus maxLength={100} className={`${field} mt-1`} value={draft} onChange={e => setDraft(e.target.value)}/></label><button className={primary} disabled={!draft.trim()}>Save title</button></form></Dialog>}
    {modal?.type === 'removeConversation' && <Dialog title="Delete conversation?" onClose={close}><div className="space-y-4 p-5"><p>Delete <strong>{modal.conversation.title}</strong> and its local turns?</p><div className="flex justify-end gap-2"><button className={outline} onClick={close}>Cancel</button><button className={primary} onClick={() => { const id = modal.conversation.id; clearTimeout(timers.current.get(id)); timers.current.delete(id); pending.current.delete(id); setConversations(prev => prev.filter(c => c.id !== id)); close(); if (active?.id === id) navigate('/app/conversations'); setNotice('Conversation deleted.') }}>Delete conversation</button></div></div></Dialog>}
    {modal?.type === 'evidence' && <Dialog title="Inspect sources" onClose={close}><div className="h-[min(75dvh,690px)]">{evidence(close)}</div></Dialog>}
    {modal?.type === 'help' && <Dialog title="About this demo" onClose={close}><div className="space-y-3 p-5 leading-6"><p>Sample documents, turns and citations are synthetic. Local changes and uploaded PDFs disappear when you reload.</p><p>Use the source panel to check a quotation against the original page. Each question stands on its own.</p><Link className={`${outline} text-accent`} onClick={close} to="/product">Explore DocuMind AI <ArrowRight size={16}/></Link></div></Dialog>}
    {notice && <div role="status" className="fixed right-4 bottom-4 z-20 max-w-[calc(100%-2rem)] rounded-xl border border-line bg-paper px-4 py-3 font-semibold shadow-lg">{notice}</div>}
  </div>
}

function SettingsView({profile}: {profile:boolean}) {
  const {theme,setTheme} = useContext(ThemeContext)
  return <div className="max-w-3xl space-y-5"><header><p className="mb-2 font-mono text-xs tracking-[.13em] text-accent uppercase">Preferences</p><h1 className="font-display text-4xl font-extrabold tracking-[-.05em]">{profile ? 'Account profile' : 'Settings'}</h1><p className="mt-2 text-muted">Change how the research workspace appears in this session.</p></header>
    <section className="rounded-xl border border-line bg-paper p-5"><h2 className="font-display text-xl font-extrabold">Account profile</h2><p className="mt-2 font-semibold">Demo Researcher</p><p className="mt-1 text-muted">This sample account is not signed in to Auth0.</p></section>
    <section className="rounded-xl border border-line bg-paper p-5"><h2 className="font-display text-xl font-extrabold">Appearance</h2><p className="mt-2 text-muted">Choose a theme. Reduced motion follows your device settings.</p><fieldset className="mt-4 flex flex-wrap gap-2"><legend className="sr-only">Color theme</legend>{(['light','dark','system'] as const).map(value => <label className={`${outline} capitalize ${theme === value ? 'border-accent bg-tint text-accent' : ''}`} key={value}><input type="radio" name="theme" value={value} className="accent-[#a44024]" checked={theme === value} onChange={() => setTheme(value)}/>{value}</label>)}</fieldset></section>
    <section className="rounded-xl border border-line bg-paper p-5"><h2 className="font-display text-xl font-extrabold">Answer language</h2><p className="mt-2 text-muted">Select Auto detect, English, Bengali or Hindi in the conversation composer. The selection applies to that question.</p></section>
    <section className="rounded-xl border border-line bg-paper p-5"><h2 className="font-display text-xl font-extrabold">About DocuMind AI</h2><p className="mt-2 text-muted">Your documents. Deeper understanding.</p><Link className={`${action} mt-2 px-0 text-accent`} to="/product">Visit the product site <ArrowRight size={16}/></Link></section>
  </div>
}

function Status({title,detail,to='/product',label='Back to product'}: {title:string; detail:string; to?:string; label?:string}) {
  return <div className="mx-auto grid min-h-[50vh] max-w-xl content-center justify-items-center gap-3 px-5 py-10 text-center"><span className="grid size-12 place-items-center rounded-xl bg-tint text-accent"><BookOpen size={22}/></span><h1 className="font-display text-3xl font-extrabold tracking-tight">{title}</h1><p className="leading-6 text-muted">{detail}</p><Link to={to} className={`${outline} mt-3`}>{label} <ArrowRight size={16}/></Link></div>
}
const features = [
  ['Evidence-grounded answers','Read answers alongside the sources that support them.'],
  ['Multilingual understanding','Ask questions in your own words and select an answer language.'],
  ['Semantic and keyword retrieval','Look for related concepts as well as exact terms.'],
  ['Persistent conversations','Return to stored conversation history in a connected workspace.'],
  ['Private workspaces','Keep research organized within an authorized workspace.'],
  ['Source verification','Open the cited page and compare it to the exact quotation.'],
]
const steps = ['Upload a PDF','Extract text','Build searchable knowledge','Ask a question','Verify the evidence']
function Product() {
  const {pathname} = useLocation()
  const explore = demoMode ? '/' : '/signin'
  const featuresOnly = pathname === '/features'
  const stepsOnly = pathname === '/how-it-works'
  return <div className="min-h-dvh bg-canvas">
    <header className="border-b border-line"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-4 py-2 sm:px-8"><Brand/><nav aria-label="Product navigation" className="order-last flex w-full flex-wrap items-center sm:order-none sm:w-auto"><Link className={action} to="/features">Features</Link><Link className={action} to="/how-it-works">How it works</Link><Link className={action} to="/signin">Sign in</Link></nav><div className="flex items-center"><ThemeButton/><Link className={`${primary} hidden sm:inline-flex`} to="/signup">Get started <ArrowUpRight size={16}/></Link></div></div></header>
    <main className="mx-auto max-w-7xl px-4 sm:px-8">
      {!featuresOnly && !stepsOnly && <section className="grid items-center gap-8 py-12 lg:grid-cols-[.9fr_1.1fr] lg:py-24">
        <div><p className="mb-5 inline-flex items-center gap-2 font-mono text-xs tracking-[.14em] text-accent uppercase"><span className="h-px w-6 bg-accent"/> Your documents. Deeper understanding.</p><h1 className="max-w-xl font-display text-5xl leading-[1.01] font-extrabold tracking-[-.06em] sm:text-6xl xl:text-7xl">Turn documents into <span className="text-accent">knowledge.</span></h1><p className="mt-5 max-w-lg text-lg leading-8 text-muted">Upload documents, explore complex information, and ask AI-powered questions with traceable evidence from your sources.</p><div className="mt-6 flex flex-wrap gap-2"><Link className={primary} to="/signup">Get started <ArrowRight size={16}/></Link><Link className={outline} to={explore}>Explore the product <ArrowUpRight size={15}/></Link></div></div>
        <div className="rounded-2xl border border-line bg-paper p-3 shadow-[0_8px_25px_#35261314] sm:p-5"><div className="flex items-center justify-between border-b border-line pb-3"><span className="font-display text-base font-extrabold">Research workspace</span><span className="font-mono text-xs tracking-wide text-accent uppercase">Sample view</span></div><div className="grid gap-3 pt-4 sm:grid-cols-[.8fr_1.2fr]"><div className="rounded-xl border border-line bg-canvas p-3"><p className="mb-3 font-semibold">Document library</p>{demoDocuments.slice(0,3).map(d => <div key={d.id} className="mb-2 flex items-center gap-2 rounded-lg border border-line bg-paper p-2 text-sm"><FileText size={15} className="shrink-0 text-accent"/>{d.name}</div>)}</div><div className="rounded-xl border border-line bg-canvas p-3"><p className="mb-3 font-semibold">DocuMind AI answer</p><p className="text-sm leading-6">Supervised learning uses labeled examples. Unsupervised learning discovers patterns in unlabeled data.</p><Link to={explore} className={`${action} my-1 px-0 text-accent`}><span className="rounded-md bg-tint px-2 py-1 font-mono text-xs">1</span> Inspect citation <ArrowUpRight size={15}/></Link><div className="rounded-lg border border-line bg-paper px-3 py-4"><p className="mb-2 font-mono text-xs tracking-wider text-muted uppercase">PDF Reader · Page 4</p><p className="border-l-2 border-accent pl-2 text-sm leading-6">Supervised learning uses labeled examples to learn a mapping from inputs to known outputs.</p></div></div></div></div>
      </section>}
      {!stepsOnly && <section className="border-t border-line py-9 sm:py-14"><h2 className="font-display text-3xl font-extrabold tracking-tight">Designed for source-grounded research</h2><div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{features.map(([title,description], i) => <article key={title} className="rounded-xl border border-line bg-paper p-5"><span className="font-mono text-xs text-accent">0{i+1}</span><h3 className="mt-3 font-display text-lg font-extrabold">{title}</h3><p className="mt-2 leading-6 text-muted">{description}</p></article>)}</div></section>}
      {!featuresOnly && <section className="border-t border-line py-9 sm:py-14"><h2 className="font-display text-3xl font-extrabold tracking-tight">How it works</h2><ol className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">{steps.map((step,i) => <li key={step} className="rounded-xl border border-line bg-paper p-4"><span className="font-mono text-xs text-accent">STEP 0{i+1}</span><p className="mt-2 font-semibold">{step}</p></li>)}</ol><Link className={`${action} mt-3 px-0 text-accent`} to={explore}>Explore DocuMind <ArrowDown size={16}/></Link></section>}
    </main>
    <footer className="border-t border-line"><div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-3 sm:px-8"><Brand/><div className="ml-auto flex"><Link className={action} to="/privacy">Privacy</Link><Link className={action} to="/terms">Terms</Link></div></div></footer>
  </div>
}

function AuthFrame({ children, signup = false }: {children:ReactNode; signup?:boolean}) {
  return <main className="grid min-h-dvh lg:grid-cols-2"><div className="flex flex-col px-6 py-6 sm:px-10"><Brand/><div className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4 py-10"><p className="font-mono text-xs tracking-[.14em] text-accent uppercase">DocuMind account</p><h1 className="font-display text-4xl font-extrabold tracking-[-.05em]">{signup ? 'Create your account' : 'Sign in to DocuMind'}</h1>{children}<Link className={`${action} self-start px-0 text-accent`} to={signup ? '/signin' : '/signup'}>{signup ? 'Already have an account?' : 'New to DocuMind?'} <ArrowRight size={16}/></Link></div></div><div className="grid content-center border-l border-line bg-rail p-8 lg:p-16"><BookOpen size={42} className="mb-5 text-accent"/><p className="max-w-md font-display text-4xl leading-tight font-extrabold tracking-[-.045em]">Your documents. Deeper understanding.</p><p className="mt-4 max-w-sm leading-6 text-muted">Read, question, and verify across your research sources.</p></div></main>
}
function AuthEntry() {
  const signup = useLocation().pathname === '/signup'
  return authConfigured ? <ConnectedAuth signup={signup}/> : <AuthFrame signup={signup}><p className="leading-6 text-muted">Auth0 isn’t configured in this environment. No account or password is collected here.</p>{demoMode && <Link className={`${primary} self-start`} to="/">Open the local demo <ArrowRight size={16}/></Link>}</AuthFrame>
}
function ConnectedAuth({signup}: {signup:boolean}) {
  const {loginWithRedirect,isLoading,error} = useAuth0()
  const [failed,setFailed] = useState(false)
  return <AuthFrame signup={signup}><p className="leading-6 text-muted">Continue to Auth0 Universal Login. DocuMind never collects your password.</p>{(failed || error) && <p role="alert" className="text-accent">Sign-in could not be completed. Try again.</p>}<button disabled={isLoading} className={`${primary} self-start`} onClick={() => { setFailed(false); void loginWithRedirect({authorizationParams:signup ? {screen_hint:'signup'} : {},appState:{returnTo:'/app/overview'}}).catch(() => setFailed(true)) }}>{isLoading ? 'Checking session…' : 'Continue with Auth0'}</button></AuthFrame>
}
function Callback() {
  return authConfigured ? <ConnectedCallback/> : <Status title="Authentication unavailable" detail="Configure your Auth0 SPA environment before using the callback." to="/signin" label="Return to sign in"/>
}
function ConnectedCallback() {
  const {isLoading,error,isAuthenticated} = useAuth0()
  if (isLoading) return <Status title="Completing sign-in" detail="Waiting for Auth0 to verify your session."/>
  return <Status title={error || !isAuthenticated ? 'Sign-in could not be completed' : 'Sign-in complete'} detail={error || !isAuthenticated ? 'Return to sign-in and try again.' : 'Continue to your protected workspace.'} to={isAuthenticated ? '/app/overview' : '/signin'} label={isAuthenticated ? 'Open workspace' : 'Return to sign in'}/>
}
function ConnectedGate() {
  const { getAccessTokenSilently, isLoading, isAuthenticated, user, error, logout } = useAuth0()
  const { theme, dark, setTheme } = useContext(ThemeContext)
  const request = useMemo(
    () =>
      createApi(async () => {
        const token = await getAccessTokenSilently()
        if (!token) throw new ApiError(401, null, null)
        return token
      }),
    [getAccessTokenSilently],
  )
  const session = useQuery({
    queryKey: ['connected-session', user?.sub],
    enabled: !isLoading && isAuthenticated,
    queryFn: ({ signal }) => request('/auth/session', authSessionResponse, { signal }),
  })
  const identity = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (identity.current && identity.current !== user?.sub) {
      queryClient.clear()
    }
    identity.current = user?.sub
  }, [user?.sub])
  if (isLoading || (isAuthenticated && session.isPending)) return <Status title="Checking your session" detail="Verifying authorization before opening the workspace."/>
  if (!isAuthenticated || error) return <Status title="Sign in required" detail="Sign in through Auth0 to access a connected workspace." to="/signin" label="Sign in"/>
  if (session.isError) return <Status title={session.error instanceof ApiError && session.error.status === 401 ? 'Session expired' : session.error instanceof ApiError && session.error.status === 403 ? 'Access denied' : 'Service unavailable'} detail={session.error instanceof ApiError ? session.error.message : 'The workspace service could not be reached.'} to="/signin" label="Return to sign in"/>
  if (!session.data || !user?.sub || session.data.data.subject !== user.sub) {
    return <Status title="Session verification failed" detail="Sign in again." to="/signin" label="Sign in"/>
  }
  return (
    <Suspense fallback={<Status title="Loading workspace" detail="Preparing your research environment."/>}>
      <ConnectedWorkspaceShell
        key={user.sub}
        subject={user.sub}
        displayName={user.name ?? user.email ?? 'Signed-in researcher'}
        email={user.email}
        request={request}
        theme={theme}
        dark={dark}
        setTheme={setTheme}
        onSignOut={() => {
          queryClient.clear()
          void logout({ logoutParams: { returnTo: window.location.origin } })
        }}
      />
    </Suspense>
  )
}
function WorkspaceRoute() {
  const {pathname} = useLocation()
  if (pathname === '/access-denied') return <Status title="Access denied" detail="You do not have permission to view this resource." to="/signin" label="Sign in"/>
  if (pathname === '/service-unavailable') return <Status title="Service unavailable" detail="The document service is not available right now. Try again later."/>
  if (pathname === '/' && !demoMode) return <Product/>
  if (pathname === '/' || /^\/app(?:\/(?:welcome|overview|documents|conversations(?:\/[^/]+)?|members|settings(?:\/profile)?))?\/?$/.test(pathname)) {
    return demoMode ? <Shell/> : authConfigured ? <ConnectedGate/> : <Status title="Workspace unavailable" detail="Configure Auth0 and the FastAPI connection to access a live workspace." to="/signin" label="Go to sign in"/>
  }
  return <Status title="Page not found" detail="The page you requested does not exist."/>
}
function Legal() {
  const privacy = useLocation().pathname === '/privacy'
  return <Status title={privacy ? 'Privacy notice' : 'Terms of service'} detail="Placeholder for legal review. This page is not an approved policy or agreement."/>
}
const router = createBrowserRouter([{Component:ThemeRoot,children:[
  {path:'product',Component:Product},{path:'features',Component:Product},{path:'how-it-works',Component:Product},
  {path:'signin',Component:AuthEntry},{path:'signup',Component:AuthEntry},{path:'auth/callback',Component:Callback},
  {path:'privacy',Component:Legal},{path:'terms',Component:Legal},{path:'*',Component:WorkspaceRoute},
]}])
export default function App() {
  const content = <QueryClientProvider client={queryClient}><RouterProvider router={router}/></QueryClientProvider>
  return authConfigured ? <Auth0Provider domain={authConfig.domain} clientId={authConfig.clientId} cacheLocation="memory" authorizationParams={{audience:authConfig.audience,scope:'openid profile email documind:access',redirect_uri:`${window.location.origin}/auth/callback`}} onRedirectCallback={() => {void router.navigate('/app/overview',{replace:true})}}>{content}</Auth0Provider> : content
}
