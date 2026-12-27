import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react'
import {
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import {
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  Ellipsis,
  FileText,
  FolderOpen,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightOpen,
  Plus,
  Search,
  Settings,
  Sun,
  Trash2,
  Upload,
  Users,
  X,
} from 'lucide-react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router'
import { z } from 'zod'
import { ApiError, type createApi } from './api'
import { ConnectedDocuments } from './ConnectedDocuments'
import {
  ConnectedConversationView,
  ConnectedEvidencePanel,
} from './ConnectedResearch'
import {
  createConversation,
  deleteConversation,
  listConversations,
  listTurns,
  readConversation,
  renameConversation,
  conversationTitle,
  type ConversationSummary,
  type ConversationTurn,
} from './conversation-api'
import {
  downloadDocument,
  listDocuments,
  readDocument,
  savePdf,
  type DocumentRecord,
} from './document-api'
import { action, Brand, Dialog, field, IconButton, outline, primary } from './ui'
import {
  createWorkspace,
  listMembers,
  listWorkspaces,
  loadProfile,
  readWorkspace,
  removeMember,
  renameWorkspace,
  upsertMember,
  workspaceName,
  type AssignableRole,
  type MembershipRecord,
  type WorkspaceRecord,
} from './workspace-api'

const PdfReader = lazy(() => import('./PdfReader'))

type Theme = 'light' | 'dark' | 'system'

type Props = {
  subject: string
  displayName: string
  email?: string
  request: ReturnType<typeof createApi>
  onSignOut: () => void
  theme: Theme
  dark: boolean
  setTheme: (value: Theme) => void
}

type ModalState =
  | { type: 'workspace' }
  | { type: 'createWorkspace' }
  | { type: 'scope' }
  | { type: 'search' }
  | { type: 'evidence' }
  | { type: 'manage'; conversation: ConversationSummary }
  | { type: 'rename'; conversation: ConversationSummary }
  | { type: 'deleteConversation'; conversation: ConversationSummary }
  | { type: 'reader'; filename: string; bytes: Uint8Array; page: number; doc: DocumentRecord }
  | { type: 'removeMember'; member: MembershipRecord }

const navItems = [
  { title: 'Overview', to: '/app/overview', Icon: LayoutDashboard },
  { title: 'Documents', to: '/app/documents', Icon: FolderOpen },
  { title: 'Conversations', to: '/app/conversations', Icon: MessageSquare },
  { title: 'Members', to: '/app/members', Icon: Users },
  { title: 'Settings', to: '/app/settings', Icon: Settings },
]

function safeError(error: unknown) {
  return error instanceof ApiError
    ? error.message
    : 'Unable to complete the request. Please try again.'
}

function mergeTurns(existing: ConversationTurn[], incoming: ConversationTurn[]) {
  const map = new Map<string, ConversationTurn>()
  for (const turn of existing) map.set(turn.id, turn)
  for (const turn of incoming) map.set(turn.id, turn)
  return [...map.values()].sort((a, b) => a.sequence_number - b.sequence_number)
}

export default function ConnectedWorkspaceShell({
  subject,
  displayName,
  email,
  request,
  onSignOut,
  theme,
  dark,
  setTheme,
}: Props) {
  const client = useQueryClient()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const activeConversationId = /^\/app\/conversations\/([^/]+)\/?$/.exec(pathname)?.[1]

  const storageKey = `documind.workspace.${subject}`
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string | null>(() => {
    try {
      const value = sessionStorage.getItem(storageKey)
      return value && z.string().uuid().safeParse(value).success ? value : null
    } catch {
      return null
    }
  })

  const [rail, setRail] = useState(false)
  const [mobile, setMobile] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(true)
  const [showEvidence, setShowEvidence] = useState(true)
  const [modal, setModal] = useState<ModalState>()
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [newWsName, setNewWsName] = useState('')
  const [renameWsDraft, setRenameWsDraft] = useState('')
  const [memberUserId, setMemberUserId] = useState('')
  const [memberRole, setMemberRole] = useState<AssignableRole>('viewer')
  const [memberFormError, setMemberFormError] = useState('')
  const [scopes, setScopes] = useState<Record<string, string[]>>({})
  const [citation, setCitation] = useState<{ turnId: string; citationId: string }>()
  const [extraConversations, setExtraConversations] = useState<ConversationSummary[]>([])
  const [convCursor, setConvCursor] = useState<string | null>(null)
  const [loadingMoreConvs, setLoadingMoreConvs] = useState(false)
  const [loadedTurns, setLoadedTurns] = useState<ConversationTurn[]>([])
  const [nextBeforeSeq, setNextBeforeSeq] = useState<number | null>(null)
  const [loadingOlderTurns, setLoadingOlderTurns] = useState(false)
  const [openingPdf, setOpeningPdf] = useState(false)
  const pdfAbortRef = useRef<AbortController | null>(null)

  useEffect(() => { setMobile(false) }, [pathname])
  useEffect(() => () => { pdfAbortRef.current?.abort() }, [])
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3500)
    return () => clearTimeout(timer)
  }, [notice])

  const selectWorkspace = useCallback((id: string) => {
    setSelectedWorkspaceId(id)
    setExtraConversations([])
    setConvCursor(null)
    setLoadedTurns([])
    setNextBeforeSeq(null)
    setCitation(undefined)
    try {
      sessionStorage.setItem(storageKey, id)
    } catch {
      // Ignore storage quota / privacy mode errors.
    }
  }, [storageKey])

  const profile = useQuery({
    queryKey: ['connected-profile', subject],
    queryFn: ({ signal }) => loadProfile(request, signal),
    refetchOnWindowFocus: false,
    retry: false,
  })

  const workspaces = useQuery({
    queryKey: ['connected-workspaces', subject],
    queryFn: ({ signal }) => listWorkspaces(request, 0, signal),
    enabled: profile.isSuccess,
    retry: false,
  })

  useEffect(() => {
    if (!workspaces.isSuccess) return
    const items = workspaces.data.items
    if (items.length === 0) {
      setSelectedWorkspaceId(null)
      return
    }
    if (!selectedWorkspaceId || !items.some(item => item.id === selectedWorkspaceId)) {
      selectWorkspace(items[0].id)
    }
  }, [workspaces.isSuccess, workspaces.data, selectedWorkspaceId, selectWorkspace])

  const workspaceDetail = useQuery({
    queryKey: ['connected-workspace', subject, selectedWorkspaceId],
    queryFn: ({ signal }) => readWorkspace(request, selectedWorkspaceId!, signal),
    enabled: profile.isSuccess && selectedWorkspaceId !== null,
    retry: false,
  })

  const activeWorkspace: WorkspaceRecord | undefined =
    workspaceDetail.data ?? workspaces.data?.items.find(item => item.id === selectedWorkspaceId)

  const workspaceId = activeWorkspace?.id ?? null

  useEffect(() => {
    if (activeWorkspace) {
      setRenameWsDraft(activeWorkspace.name)
    }
  }, [activeWorkspace?.id, activeWorkspace?.name])

  const conversationsQuery = useQuery({
    queryKey: ['connected-conversations', subject, workspaceId],
    queryFn: ({ signal }) => listConversations(request, workspaceId!, { limit: 20 }, signal),
    enabled: workspaceId !== null,
    retry: false,
  })

  useEffect(() => {
    if (conversationsQuery.isSuccess) {
      setConvCursor(conversationsQuery.data.next_cursor)
      setExtraConversations([])
    }
  }, [conversationsQuery.data, conversationsQuery.isSuccess])

  const allConversations = useMemo(() => {
    const base = conversationsQuery.data?.items ?? []
    const map = new Map<string, ConversationSummary>()
    for (const item of base) map.set(item.id, item)
    for (const item of extraConversations) map.set(item.id, item)
    return [...map.values()].sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  }, [conversationsQuery.data?.items, extraConversations])

  const documentsSummary = useQuery({
    queryKey: ['connected-documents', subject, workspaceId, 0, '', 'stored', 'newest'],
    queryFn: ({ signal }) =>
      listDocuments(request, workspaceId!, { offset: 0, limit: 50, status: 'stored', sort: 'newest' }, signal),
    enabled: workspaceId !== null,
    retry: false,
  })

  const activeConversationQuery = useQuery({
    queryKey: ['connected-conversation', subject, workspaceId, activeConversationId],
    queryFn: ({ signal }) => readConversation(request, workspaceId!, activeConversationId!, signal),
    enabled: Boolean(
      workspaceId &&
      activeConversationId &&
      z.string().uuid().safeParse(activeConversationId).success,
    ),
    retry: false,
  })

  const turnsQuery = useQuery({
    queryKey: ['connected-turns', subject, workspaceId, activeConversationId],
    queryFn: ({ signal }) => listTurns(request, workspaceId!, activeConversationId!, { limit: 20 }, signal),
    enabled: Boolean(workspaceId && activeConversationId && activeConversationQuery.isSuccess),
    retry: false,
  })

  useEffect(() => {
    setLoadedTurns([])
    setNextBeforeSeq(null)
    setCitation(undefined)
  }, [workspaceId, activeConversationId])

  useEffect(() => {
    if (turnsQuery.isSuccess) {
      setLoadedTurns(prev => mergeTurns(prev, turnsQuery.data.items))
      setNextBeforeSeq(turnsQuery.data.next_before_sequence)
    }
  }, [turnsQuery.data, turnsQuery.isSuccess])

  const membersQuery = useQuery({
    queryKey: ['connected-members', subject, workspaceId],
    queryFn: ({ signal }) => listMembers(request, workspaceId!, 0, signal),
    enabled: workspaceId !== null && pathname === '/app/members',
    retry: false,
  })

  const createWsMutation = useMutation({
    mutationFn: (name: string) => createWorkspace(request, name),
    retry: false,
    onSuccess: async ws => {
      setNewWsName('')
      setModal(undefined)
      selectWorkspace(ws.id)
      await client.invalidateQueries({ queryKey: ['connected-workspaces', subject] })
      setNotice(`Workspace "${ws.name}" created.`)
      navigate('/app/overview')
    },
  })

  const renameWsMutation = useMutation({
    mutationFn: (name: string) => renameWorkspace(request, workspaceId!, name),
    retry: false,
    onSuccess: async ws => {
      await client.invalidateQueries({ queryKey: ['connected-workspaces', subject] })
      await client.invalidateQueries({ queryKey: ['connected-workspace', subject, ws.id] })
      setNotice('Workspace renamed.')
    },
  })

  const createConvMutation = useMutation({
    mutationFn: async ({ title, docId }: { title?: string; docId?: string }) => {
      const created = await createConversation(request, workspaceId!, title)
      return { created, docId }
    },
    retry: false,
    onSuccess: async ({ created, docId }) => {
      if (docId) {
        setScopes(prev => ({ ...prev, [created.id]: [docId] }))
      }
      await client.invalidateQueries({ queryKey: ['connected-conversations', subject, workspaceId] })
      setMobile(false)
      setModal(undefined)
      navigate(`/app/conversations/${created.id}`)
    },
  })

  const renameConvMutation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      renameConversation(request, workspaceId!, id, title),
    retry: false,
    onSuccess: async updated => {
      setModal(undefined)
      await client.invalidateQueries({ queryKey: ['connected-conversations', subject, workspaceId] })
      await client.invalidateQueries({ queryKey: ['connected-conversation', subject, workspaceId, updated.id] })
      setNotice('Conversation renamed.')
    },
  })

  const deleteConvMutation = useMutation({
    mutationFn: (id: string) => deleteConversation(request, workspaceId!, id),
    retry: false,
    onSuccess: async (_, deletedId) => {
      setModal(undefined)
      setExtraConversations(prev => prev.filter(item => item.id !== deletedId))
      await client.invalidateQueries({ queryKey: ['connected-conversations', subject, workspaceId] })
      if (activeConversationId === deletedId) navigate('/app/conversations')
      setNotice('Conversation deleted.')
    },
  })

  const upsertMemberMutation = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: AssignableRole }) =>
      upsertMember(request, workspaceId!, userId, role),
    retry: false,
    onSuccess: async () => {
      setMemberUserId('')
      setMemberFormError('')
      await client.invalidateQueries({ queryKey: ['connected-members', subject, workspaceId] })
      setNotice('Member access updated.')
    },
  })

  const removeMemberMutation = useMutation({
    mutationFn: (userId: string) => removeMember(request, workspaceId!, userId),
    retry: false,
    onSuccess: async () => {
      setModal(undefined)
      await client.invalidateQueries({ queryKey: ['connected-members', subject, workspaceId] })
      setNotice('Member removed.')
    },
  })

  const openVerifiedPdf = useCallback(async (docOrId: DocumentRecord | string, _filename?: string, page = 1) => {
    if (!workspaceId) return
    pdfAbortRef.current?.abort()
    const controller = new AbortController()
    pdfAbortRef.current = controller
    setOpeningPdf(true)
    try {
      const doc = typeof docOrId === 'string'
        ? await readDocument(request, workspaceId, docOrId, controller.signal)
        : docOrId
      const blob = await downloadDocument(request, workspaceId, doc, controller.signal)
      const bytes = new Uint8Array(await blob.arrayBuffer())
      if (controller.signal.aborted) return
      setModal({ type: 'reader', filename: doc.original_filename, bytes, page, doc })
    } catch (error) {
      if (!controller.signal.aborted) {
        setNotice(safeError(error))
      }
    } finally {
      if (!controller.signal.aborted) setOpeningPdf(false)
    }
  }, [workspaceId, request])

  const loadMoreConversations = async () => {
    if (!workspaceId || !convCursor || loadingMoreConvs) return
    setLoadingMoreConvs(true)
    try {
      const page = await listConversations(request, workspaceId, { limit: 20, cursor: convCursor })
      setExtraConversations(prev => [...prev, ...page.items])
      setConvCursor(page.next_cursor)
    } catch (error) {
      setNotice(safeError(error))
    } finally {
      setLoadingMoreConvs(false)
    }
  }

  const loadOlderTurns = async () => {
    if (!workspaceId || !activeConversationId || nextBeforeSeq == null || loadingOlderTurns) return
    setLoadingOlderTurns(true)
    try {
      const page = await listTurns(request, workspaceId, activeConversationId, {
        limit: 20,
        beforeSequence: nextBeforeSeq,
      })
      setLoadedTurns(prev => mergeTurns(prev, page.items))
      setNextBeforeSeq(page.next_before_sequence)
    } catch (error) {
      setNotice(safeError(error))
    } finally {
      setLoadingOlderTurns(false)
    }
  }

  const handleTurnUpdated = useCallback((updated: ConversationTurn) => {
    setLoadedTurns(prev => mergeTurns(prev, [updated]))
    if (workspaceId) {
      void client.invalidateQueries({ queryKey: ['connected-conversations', subject, workspaceId] })
    }
  }, [client, subject, workspaceId])

  const latestCitedTurn = [...loadedTurns]
    .reverse()
    .find(turn => turn.status === 'answered' && (turn.response?.citations.length ?? 0) > 0)
  const selectedTurn = citation
    ? loadedTurns.find(turn => turn.id === citation.turnId && turn.status === 'answered')
    : latestCitedTurn
  const selectedSource = citation
    ? selectedTurn?.response?.citations.find(c => c.citation_id === citation.citationId)
    : selectedTurn?.response?.citations[0]
  const activeConversation = activeConversationQuery.data
  const activeScope = activeConversation ? (scopes[activeConversation.id] ?? []) : []
  const isConversationRoute = Boolean(activeConversationId)
  const pageName = navItems.find(item => pathname.startsWith(item.to))?.title ?? 'Workspace'
  const close = () => setModal(undefined)
  const canRenameWorkspace = activeWorkspace?.role === 'owner' || activeWorkspace?.role === 'admin'
  const canManageMembers = activeWorkspace?.role === 'owner'

  if (profile.isPending) {
    return (
      <div className="mx-auto grid min-h-dvh max-w-xl content-center justify-items-center gap-3 p-6 text-center">
        <BookOpen size={28} className="text-accent"/>
        <p role="status" className="text-muted">Provisioning your authenticated workspace profile…</p>
      </div>
    )
  }

  if (profile.isError) {
    return (
      <div className="mx-auto grid min-h-dvh max-w-xl content-center justify-items-center gap-4 p-6 text-center">
        <h1 className="font-display text-3xl font-extrabold">Unable to load profile</h1>
        <p role="alert" className="text-muted">{safeError(profile.error)}</p>
        <div className="flex gap-2">
          <button className={primary} onClick={() => void profile.refetch()}>Retry</button>
          <button className={outline} onClick={onSignOut}><LogOut size={16}/> Sign out</button>
        </div>
      </div>
    )
  }

  if (workspaces.isPending) {
    return (
      <div className="mx-auto grid min-h-dvh max-w-xl content-center justify-items-center gap-3 p-6 text-center">
        <BookOpen size={28} className="text-accent"/>
        <p role="status" className="text-muted">Loading your workspaces…</p>
      </div>
    )
  }

  if (workspaces.isError) {
    return (
      <div className="mx-auto grid min-h-dvh max-w-xl content-center justify-items-center gap-4 p-6 text-center">
        <h1 className="font-display text-3xl font-extrabold">Unable to load workspaces</h1>
        <p role="alert" className="text-muted">{safeError(workspaces.error)}</p>
        <div className="flex gap-2">
          <button className={primary} onClick={() => void workspaces.refetch()}>Retry</button>
          <button className={outline} onClick={onSignOut}><LogOut size={16}/> Sign out</button>
        </div>
      </div>
    )
  }

  // First-time user with zero workspaces.
  if (!activeWorkspace) {
    return (
      <div className="min-h-dvh bg-canvas p-5">
        <div className="mx-auto flex max-w-5xl items-center justify-between">
          <Brand/>
          <button className={outline} onClick={onSignOut}><LogOut size={16}/> Sign out</button>
        </div>
        <main className="mx-auto mt-16 max-w-md space-y-5 rounded-2xl border border-line bg-paper p-7">
          <p className="font-mono text-xs tracking-[.14em] text-accent uppercase">Welcome</p>
          <h1 className="font-display text-3xl font-extrabold tracking-[-.04em]">Create your first workspace</h1>
          <p className="leading-6 text-muted">Workspaces keep your uploaded PDFs, embeddings, members, and conversations isolated.</p>
          <form
            className="space-y-3"
            onSubmit={(event: FormEvent) => {
              event.preventDefault()
              if (!createWsMutation.isPending && workspaceName.safeParse(newWsName).success) {
                createWsMutation.mutate(newWsName)
              }
            }}
          >
            <input
              aria-label="Workspace name"
              placeholder="e.g. Research Lab"
              className={field}
              maxLength={150}
              value={newWsName}
              onChange={event => setNewWsName(event.target.value)}
            />
            {createWsMutation.isError && (
              <p role="alert" className="text-sm text-accent">{safeError(createWsMutation.error)}</p>
            )}
            <button
              className={`${primary} w-full`}
              disabled={createWsMutation.isPending || !workspaceName.safeParse(newWsName).success}
              type="submit"
            >
              <Plus size={17}/>
              {createWsMutation.isPending ? 'Creating…' : 'Create workspace'}
            </button>
          </form>
        </main>
      </div>
    )
  }

  const storedDocs = documentsSummary.data?.items ?? []
  const initials = displayName.trim().slice(0, 2).toUpperCase() || 'DM'

  const heading = (title: string, description: string, buttons?: ReactNode) => (
    <div className="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <p className="mb-2 font-mono text-xs tracking-[.13em] text-accent uppercase">{activeWorkspace.name}</p>
        <h1 className="font-display text-4xl font-extrabold tracking-[-.05em]">{title}</h1>
        <p className="mt-2 max-w-xl leading-6 text-muted">{description}</p>
      </div>
      {buttons}
    </div>
  )

  const conversationRows = (items: ConversationSummary[]) =>
    items.length ? (
      <ul className="divide-y divide-line rounded-xl border border-line bg-paper">
        {items.map(item => (
          <li key={item.id} className="flex items-center gap-2 px-3 py-1.5">
            <MessageSquare size={17} className="shrink-0 text-accent"/>
            <Link
              to={`/app/conversations/${item.id}`}
              className="flex min-h-12 min-w-0 flex-1 flex-col justify-center gap-0.5 px-1 hover:text-accent"
            >
              <span className="truncate font-semibold">{item.title}</span>
              <span className="text-sm text-muted">
                Updated {new Date(item.updated_at).toLocaleDateString()} · Created {new Date(item.created_at).toLocaleDateString()}
              </span>
            </Link>
            <IconButton label={`Manage ${item.title}`} onClick={() => setModal({ type: 'manage', conversation: item })}>
              <Ellipsis size={18}/>
            </IconButton>
          </li>
        ))}
      </ul>
    ) : (
      <p className="rounded-xl border border-dashed border-line bg-paper p-5 text-muted">
        No conversations yet. Start a new research conversation to ask questions about your documents.
      </p>
    )

  const sidebar = (compact: boolean) => (
    <div className={`flex h-full min-h-0 flex-col ${compact ? 'px-2' : 'px-3.5'}`}>
      <div className={`flex h-[65px] shrink-0 items-center ${compact ? 'justify-center' : 'justify-between gap-1 px-1'}`}>
        <Brand mark={compact}/>
        {!compact && (
          <IconButton
            label={mobile ? 'Close navigation' : 'Collapse navigation'}
            onClick={() => mobile ? setMobile(false) : setRail(true)}
          >
            {mobile ? <X size={18}/> : <PanelLeftClose size={17}/>}
          </IconButton>
        )}
      </div>

      {compact && (
        <IconButton label="Expand navigation" onClick={() => setRail(false)} className="mx-auto mb-2">
          <PanelLeftOpen size={17}/>
        </IconButton>
      )}

      <button
        type="button"
        aria-label="Switch workspace"
        onClick={() => { setMobile(false); setModal({ type: 'workspace' }) }}
        className={`mb-3.5 flex min-h-12 items-center rounded-xl border border-line bg-paper text-left hover:border-accent/45 ${compact ? 'mx-auto w-11 justify-center' : 'w-full gap-2.5 px-2.5'}`}
      >
        <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-[#e9dfcd] font-display text-sm font-extrabold text-[#664a2f]">
          {activeWorkspace.name.slice(0, 1).toUpperCase()}
        </span>
        {!compact && (
          <>
            <span className="min-w-0 flex-1 truncate font-semibold">{activeWorkspace.name}</span>
            <ChevronsUpDown size={15} className="shrink-0 text-muted"/>
          </>
        )}
      </button>

      <button
        type="button"
        aria-label="New conversation"
        disabled={createConvMutation.isPending}
        onClick={() => createConvMutation.mutate({})}
        className={`${primary} mb-5 ${compact ? 'mx-auto w-11 px-0' : 'w-full justify-start'}`}
      >
        <Plus size={18}/>
        {!compact && (createConvMutation.isPending ? 'Creating…' : 'New conversation')}
      </button>

      {!compact && (
        <div className="mb-1.5 px-2.5 font-mono text-xs font-medium tracking-[.12em] text-muted uppercase">
          Workspace
        </div>
      )}

      <nav aria-label="Workspace navigation" className="space-y-0.5">
        {navItems.map(({ title, to, Icon }) => {
          const current = pathname.startsWith(to) || (title === 'Overview' && (pathname === '/app' || pathname === '/app/welcome'))
          return (
            <NavLink
              key={to}
              to={to}
              aria-label={title}
              title={compact ? title : undefined}
              className={`flex min-h-11 items-center gap-2.5 rounded-lg ${compact ? 'justify-center' : 'px-2.5'} ${
                current ? 'font-semibold' : 'text-muted hover:bg-line hover:text-ink'
              }`}
              style={current ? { background: 'var(--tint)', color: 'var(--accent)' } : undefined}
            >
              <Icon size={17} strokeWidth={1.8}/>
              {!compact && title}
            </NavLink>
          )
        })}
      </nav>

      {!compact && (
        <div className="mt-5 min-h-0 flex-1 overflow-auto border-t border-line pt-2 [scrollbar-width:thin]">
          <div className="flex items-center justify-between">
            <button
              type="button"
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen(!historyOpen)}
              className="flex min-h-11 items-center gap-1.5 rounded-md px-2.5 font-mono text-xs font-medium tracking-[.09em] text-muted uppercase"
            >
              {historyOpen ? <ChevronDown size={14}/> : <ChevronRight size={14}/>}
              Recent chats
            </button>
            <IconButton label="Search conversations" onClick={() => { setMobile(false); setDraft(''); setModal({ type: 'search' }) }}>
              <Search size={15}/>
            </IconButton>
          </div>
          {historyOpen && (
            <ul>
              {allConversations.slice(0, 6).map(item => (
                <li key={item.id}>
                  <Link
                    aria-current={activeConversationId === item.id ? 'page' : undefined}
                    to={`/app/conversations/${item.id}`}
                    className={`flex min-h-11 items-center gap-2.5 rounded-lg px-2.5 ${
                      activeConversationId === item.id
                        ? 'bg-paper font-semibold text-ink ring-1 ring-line ring-inset'
                        : 'text-muted hover:bg-line'
                    }`}
                  >
                    <span className={`size-1.5 shrink-0 rounded-full ${activeConversationId === item.id ? 'bg-accent' : 'bg-muted/55'}`}/>
                    <span className="truncate">{item.title}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className={`mt-auto shrink-0 border-t border-line pt-3 pb-3 ${compact ? 'grid justify-items-center' : ''}`}>
        <Link
          to="/app/settings/profile"
          aria-label="Account profile"
          className={`flex min-h-11 items-center gap-2.5 rounded-lg hover:bg-line ${compact ? 'justify-center' : 'px-1.5'}`}
        >
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-[#e8dfd4] text-xs font-bold text-[#664935]">
            {initials}
          </span>
          {!compact && (
            <span className="min-w-0 flex-1">
              <span className="block truncate font-semibold">{displayName}</span>
              <span className="block truncate text-xs capitalize text-muted">{activeWorkspace.role}</span>
            </span>
          )}
        </Link>
        {!compact && (
          <button type="button" onClick={onSignOut} className={`${action} mt-1 w-full justify-start text-muted`}>
            <LogOut size={16}/> Sign out
          </button>
        )}
      </div>
    </div>
  )

  const evidencePanel = (dismiss: () => void) => (
    <ConnectedEvidencePanel
      turn={selectedTurn}
      citation={selectedSource}
      onSelectCitation={citationId => selectedTurn && setCitation({ turnId: selectedTurn.id, citationId })}
      onClose={dismiss}
      onOpenPdfPage={(docId, filename, page) => void openVerifiedPdf(docId, filename, page)}
      openingPdf={openingPdf}
    />
  )

  return (
    <div className="flex h-dvh min-h-0 w-full overflow-hidden">
      <aside
        className={`hidden h-full shrink-0 border-r border-line bg-rail transition-[width] duration-200 lg:block ${rail ? 'w-[68px]' : 'w-[244px] xl:w-[250px]'}`}
        aria-label="Workspace sidebar"
      >
        {sidebar(rail)}
      </aside>

      {mobile && (
        <Dialog title="Workspace navigation" onClose={() => setMobile(false)}>
          <div className="h-[min(72dvh,720px)] bg-rail">{sidebar(false)}</div>
        </Dialog>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-[65px] shrink-0 items-center justify-between gap-2 border-b border-line bg-canvas px-2 sm:px-5 xl:px-7">
          <div className="flex min-w-0 items-center gap-1 sm:gap-2">
            <IconButton label="Open navigation" className="lg:hidden" onClick={() => setMobile(true)}>
              <Menu size={20}/>
            </IconButton>
            <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-sm">
              <Link className="hidden min-h-11 shrink-0 items-center text-muted hover:text-accent sm:flex" to="/app/overview">
                {activeWorkspace.name}
              </Link>
              <ChevronRight size={14} className="hidden shrink-0 text-muted sm:block"/>
              <Link
                to={isConversationRoute ? '/app/conversations' : pathname}
                className={`flex min-h-11 items-center truncate ${isConversationRoute ? 'text-muted hover:text-accent' : 'font-semibold'}`}
              >
                {isConversationRoute ? 'Conversations' : pageName}
              </Link>
              {activeConversation && (
                <>
                  <ChevronRight size={14} className="hidden shrink-0 text-muted md:block"/>
                  <span className="hidden truncate font-semibold md:inline">{activeConversation.title}</span>
                </>
              )}
            </nav>
          </div>

          <div className="flex shrink-0 items-center gap-0.5 sm:gap-1.5">
            <span className="mr-1 hidden items-center gap-1.5 rounded-full border border-line bg-paper px-2.5 py-1.5 font-mono text-xs text-muted sm:flex">
              <span className="size-1.5 rounded-full bg-emerald-600"/> Connected
            </span>
            <IconButton label={dark ? 'Switch to light theme' : 'Switch to dark theme'} onClick={() => setTheme(dark ? 'light' : 'dark')}>
              {dark ? <Sun size={18}/> : <Moon size={18}/>}
            </IconButton>
            {activeConversation && (
              <>
                <IconButton
                  label="Show source evidence"
                  pressed={showEvidence}
                  onClick={() => matchMedia('(min-width: 1100px)').matches ? setShowEvidence(!showEvidence) : setModal({ type: 'evidence' })}
                >
                  <PanelRightOpen size={18}/>
                </IconButton>
                <IconButton label="Conversation actions" onClick={() => setModal({ type: 'manage', conversation: activeConversation })}>
                  <Ellipsis size={19}/>
                </IconButton>
              </>
            )}
          </div>
        </header>

        {isConversationRoute ? (
          activeConversationQuery.isPending || turnsQuery.isPending ? (
            <div className="grid flex-1 place-items-center p-6 text-muted" role="status">
              Loading conversation history…
            </div>
          ) : activeConversationQuery.isError ? (
            <div className="mx-auto grid max-w-xl flex-1 content-center justify-items-center gap-3 p-6 text-center">
              <h1 className="font-display text-3xl font-extrabold">Conversation unavailable</h1>
              <p role="alert" className="text-muted">{safeError(activeConversationQuery.error)}</p>
              <Link className={outline} to="/app/conversations">Back to conversations</Link>
            </div>
          ) : activeConversation ? (
            <div className="flex min-h-0 flex-1">
              <ConnectedConversationView
                key={`${workspaceId}-${activeConversation.id}`}
                workspaceId={workspaceId!}
                conversation={activeConversation}
                turns={loadedTurns}
                hasOlder={nextBeforeSeq !== null}
                loadingOlder={loadingOlderTurns}
                onLoadOlder={() => void loadOlderTurns()}
                docs={storedDocs}
                scope={activeScope}
                setScope={next => setScopes(prev => ({ ...prev, [activeConversation.id]: next }))}
                selectedCitation={citation}
                onSelectCitation={(turn, citationId) => {
                  setCitation({ turnId: turn.id, citationId })
                  setShowEvidence(true)
                  if (!matchMedia('(min-width: 1100px)').matches) setModal({ type: 'evidence' })
                }}
                onOpenScope={() => setModal({ type: 'scope' })}
                onTurnUpdated={handleTurnUpdated}
                request={request}
              />
              {showEvidence && (
                <aside className="hidden w-[326px] shrink-0 border-l border-line min-[1100px]:block xl:w-[352px] 2xl:w-[385px]" aria-label="Evidence panel">
                  {evidencePanel(() => setShowEvidence(false))}
                </aside>
              )}
            </div>
          ) : null
        ) : (
          <main className="min-h-0 flex-1 overflow-auto">
            <div className="mx-auto max-w-6xl px-4 py-8 sm:px-8 sm:py-10">
              {pathname === '/app/documents' ? (
                <>
                  {heading(
                    'Document library',
                    'Upload PDFs, monitor extraction and embedding status, search, verify downloads, and open pages directly.',
                  )}
                  <ConnectedDocuments
                    key={`${subject}-${workspaceId}`}
                    subject={subject}
                    workspaceId={workspaceId!}
                    role={activeWorkspace.role}
                    request={request}
                    onOpenPdf={(doc, page) => void openVerifiedPdf(doc, doc.original_filename, page ?? 1)}
                    onAsk={doc => createConvMutation.mutate({ title: doc.original_filename.replace(/\.pdf$/i, ''), docId: doc.id })}
                  />
                </>
              ) : pathname === '/app/conversations' ? (
                <>
                  {heading(
                    'Conversation history',
                    'Persistent source-grounded conversations stored in PostgreSQL.',
                    <button
                      className={primary}
                      disabled={createConvMutation.isPending}
                      onClick={() => createConvMutation.mutate({})}
                    >
                      <Plus size={17}/> New conversation
                    </button>,
                  )}
                  {conversationsQuery.isPending && <p role="status" className="text-muted">Loading conversations…</p>}
                  {conversationsQuery.isError && <p role="alert" className="text-accent">{safeError(conversationsQuery.error)}</p>}
                  {conversationsQuery.isSuccess && (
                    <>
                      {conversationRows(allConversations)}
                      {convCursor && (
                        <button
                          className={`${outline} mt-4`}
                          disabled={loadingMoreConvs}
                          onClick={() => void loadMoreConversations()}
                        >
                          {loadingMoreConvs ? 'Loading…' : 'Load more'}
                        </button>
                      )}
                    </>
                  )}
                </>
              ) : pathname === '/app/members' ? (
                <>
                  {heading(
                    'Workspace members',
                    'Manage role-based workspace access. Backend authorization remains authoritative for every operation.',
                  )}
                  {canManageMembers && (
                    <form
                      className="mb-6 flex flex-wrap items-end gap-3 rounded-xl border border-line bg-paper p-5"
                      onSubmit={(event: FormEvent) => {
                        event.preventDefault()
                        const parsed = z.string().uuid().safeParse(memberUserId.trim())
                        if (!parsed.success) {
                          setMemberFormError('Enter a valid user UUID.')
                          return
                        }
                        setMemberFormError('')
                        upsertMemberMutation.mutate({ userId: parsed.data, role: memberRole })
                      }}
                    >
                      <label className="min-w-60 flex-1 space-y-1">
                        <span className="text-sm font-semibold">User ID (UUID)</span>
                        <input
                          className={field}
                          placeholder="00000000-0000-0000-0000-000000000000"
                          value={memberUserId}
                          onChange={event => setMemberUserId(event.target.value)}
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-sm font-semibold">Role</span>
                        <select
                          aria-label="Member role"
                          className={`${field} w-auto`}
                          value={memberRole}
                          onChange={event => setMemberRole(event.target.value as AssignableRole)}
                        >
                          <option value="viewer">Viewer</option>
                          <option value="member">Member</option>
                          <option value="admin">Admin</option>
                        </select>
                      </label>
                      <button className={primary} disabled={upsertMemberMutation.isPending} type="submit">
                        {upsertMemberMutation.isPending ? 'Saving…' : 'Add / update member'}
                      </button>
                      {(memberFormError || upsertMemberMutation.isError) && (
                        <p role="alert" className="basis-full text-sm text-accent">
                          {memberFormError || safeError(upsertMemberMutation.error)}
                        </p>
                      )}
                    </form>
                  )}

                  {membersQuery.isPending && <p role="status" className="text-muted">Loading members…</p>}
                  {membersQuery.isError && <p role="alert" className="text-accent">{safeError(membersQuery.error)}</p>}
                  {membersQuery.isSuccess && (
                    <ul className="divide-y divide-line rounded-xl border border-line bg-paper">
                      {membersQuery.data.items.map(member => (
                        <li key={member.user_id} className="flex flex-wrap items-center gap-3 p-4">
                          <span className="grid size-10 shrink-0 place-items-center rounded-full bg-tint font-mono text-xs font-bold text-accent">
                            {member.user_id.slice(0, 2).toUpperCase()}
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="truncate font-mono text-sm font-semibold">{member.user_id}</p>
                            <p className="text-sm text-muted">
                              Joined {new Date(member.created_at).toLocaleDateString()}
                              {member.user_id === profile.data.id ? ' · You' : ''}
                            </p>
                          </div>
                          <span className="rounded-md bg-rail px-2.5 py-1 font-mono text-xs capitalize">
                            {member.role}
                          </span>
                          {canManageMembers && member.role !== 'owner' && (
                            <button
                              type="button"
                              className={outline}
                              aria-label={`Remove member ${member.user_id}`}
                              onClick={() => setModal({ type: 'removeMember', member })}
                            >
                              <Trash2 size={16}/>
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : pathname.startsWith('/app/settings') ? (
                <div className="max-w-3xl space-y-5">
                  {heading(
                    pathname.endsWith('/profile') ? 'Account profile' : 'Settings',
                    'Manage your workspace preferences, appearance, and authenticated session.',
                  )}

                  <section className="rounded-xl border border-line bg-paper p-5">
                    <h2 className="font-display text-xl font-extrabold">Account profile</h2>
                    <p className="mt-2 font-semibold">{displayName}</p>
                    {email && <p className="text-sm text-muted">{email}</p>}
                    <p className="mt-2 font-mono text-xs text-muted">User ID: {profile.data.id}</p>
                    <p className="mt-1 text-sm capitalize text-muted">Workspace role: {activeWorkspace.role}</p>
                    <button className={`${outline} mt-4`} onClick={onSignOut}>
                      <LogOut size={16}/> Sign out
                    </button>
                  </section>

                  <section className="rounded-xl border border-line bg-paper p-5">
                    <h2 className="font-display text-xl font-extrabold">Workspace details</h2>
                    {canRenameWorkspace ? (
                      <form
                        className="mt-3 flex flex-wrap gap-2"
                        onSubmit={(event: FormEvent) => {
                          event.preventDefault()
                          if (!renameWsMutation.isPending && workspaceName.safeParse(renameWsDraft).success) {
                            renameWsMutation.mutate(renameWsDraft)
                          }
                        }}
                      >
                        <input
                          aria-label="Workspace name"
                          maxLength={150}
                          className={`${field} flex-1`}
                          value={renameWsDraft}
                          onChange={event => setRenameWsDraft(event.target.value)}
                        />
                        <button
                          className={primary}
                          type="submit"
                          disabled={
                            renameWsMutation.isPending ||
                            !workspaceName.safeParse(renameWsDraft).success ||
                            renameWsDraft.trim() === activeWorkspace.name
                          }
                        >
                          {renameWsMutation.isPending ? 'Saving…' : 'Rename workspace'}
                        </button>
                      </form>
                    ) : (
                      <p className="mt-2 text-muted">{activeWorkspace.name} (only owners and admins can rename workspaces).</p>
                    )}
                    {renameWsMutation.isError && (
                      <p role="alert" className="mt-2 text-sm text-accent">{safeError(renameWsMutation.error)}</p>
                    )}
                  </section>

                  <section className="rounded-xl border border-line bg-paper p-5">
                    <h2 className="font-display text-xl font-extrabold">Appearance</h2>
                    <p className="mt-2 text-muted">Choose a theme. Reduced motion follows your device settings.</p>
                    <fieldset className="mt-4 flex flex-wrap gap-2">
                      <legend className="sr-only">Color theme</legend>
                      {(['light', 'dark', 'system'] as const).map(value => (
                        <label className={`${outline} capitalize ${theme === value ? 'border-accent bg-tint text-accent' : ''}`} key={value}>
                          <input
                            type="radio"
                            name="theme"
                            value={value}
                            className="accent-[#a44024]"
                            checked={theme === value}
                            onChange={() => setTheme(value)}
                          />
                          {value}
                        </label>
                      ))}
                    </fieldset>
                  </section>
                </div>
              ) : (
                <>
                  {heading(
                    pathname === '/app/welcome' ? 'Welcome to DocuMind AI' : 'Workspace overview',
                    'Your documents. Deeper understanding. Upload PDFs or start a source-grounded research conversation.',
                    <Link className={primary} to="/app/documents"><Upload size={17}/> Upload PDF</Link>,
                  )}

                  <div className="mb-8 grid gap-3 sm:grid-cols-3">
                    <div className="rounded-xl border border-line bg-paper p-5">
                      <div className="font-display text-3xl font-extrabold">{storedDocs.length}{documentsSummary.data?.has_more ? '+' : ''}</div>
                      <div className="mt-1 text-muted">Stored documents</div>
                    </div>
                    <div className="rounded-xl border border-line bg-paper p-5">
                      <div className="font-display text-3xl font-extrabold">{allConversations.length}{convCursor ? '+' : ''}</div>
                      <div className="mt-1 text-muted">Conversations</div>
                    </div>
                    <div className="rounded-xl border border-line bg-paper p-5">
                      <div className="font-display text-3xl font-extrabold capitalize">{activeWorkspace.role}</div>
                      <div className="mt-1 text-muted">Your access role</div>
                    </div>
                  </div>

                  <div className="grid gap-7 xl:grid-cols-2">
                    <section>
                      <div className="mb-3 flex items-center justify-between">
                        <h2 className="font-display text-xl font-extrabold">Recent documents</h2>
                        <Link to="/app/documents" className={`${action} text-accent`}>Browse library <ArrowUpRight size={15}/></Link>
                      </div>
                      <div className="space-y-2">
                        {storedDocs.length === 0 ? (
                          <p className="rounded-xl border border-dashed border-line bg-paper p-5 text-muted">No stored PDFs yet.</p>
                        ) : (
                          storedDocs.slice(0, 4).map(doc => (
                            <button
                              type="button"
                              key={doc.id}
                              onClick={() => void openVerifiedPdf(doc, doc.original_filename, 1)}
                              className={`${outline} w-full justify-start text-left`}
                            >
                              <FileText size={17} className="shrink-0 text-accent"/>
                              <span className="truncate">{doc.original_filename}</span>
                            </button>
                          ))
                        )}
                      </div>
                    </section>

                    <section>
                      <div className="mb-3 flex items-center justify-between">
                        <h2 className="font-display text-xl font-extrabold">Recent conversations</h2>
                        <button className={`${action} text-accent`} onClick={() => createConvMutation.mutate({})}>
                          Start conversation <ArrowRight size={15}/>
                        </button>
                      </div>
                      {conversationRows(allConversations.slice(0, 4))}
                    </section>
                  </div>
                </>
              )}
            </div>
          </main>
        )}
      </div>

      {modal?.type === 'workspace' && (
        <Dialog title="Select a workspace" onClose={close}>
          <div className="space-y-2 p-5">
            {workspaces.data.items.map(ws => (
              <button
                type="button"
                key={ws.id}
                onClick={() => { selectWorkspace(ws.id); close(); navigate('/app/overview') }}
                className={`${outline} w-full justify-start ${ws.id === activeWorkspace.id ? 'border-accent bg-tint text-accent' : ''}`}
              >
                <BookOpen size={17}/>
                <span className="truncate">{ws.name}</span>
                <span className="ml-auto font-mono text-xs capitalize">{ws.role}</span>
              </button>
            ))}
            <button
              type="button"
              className={`${primary} mt-2 w-full`}
              onClick={() => { setNewWsName(''); setModal({ type: 'createWorkspace' }) }}
            >
              <Plus size={17}/> Create workspace
            </button>
          </div>
        </Dialog>
      )}

      {modal?.type === 'createWorkspace' && (
        <Dialog title="Create workspace" onClose={close}>
          <form
            className="space-y-3 p-5"
            onSubmit={(event: FormEvent) => {
              event.preventDefault()
              if (!createWsMutation.isPending && workspaceName.safeParse(newWsName).success) {
                createWsMutation.mutate(newWsName)
              }
            }}
          >
            <label className="block space-y-1 font-semibold">
              Workspace name
              <input
                autoFocus
                maxLength={150}
                className={field}
                value={newWsName}
                onChange={event => setNewWsName(event.target.value)}
              />
            </label>
            {createWsMutation.isError && <p role="alert" className="text-sm text-accent">{safeError(createWsMutation.error)}</p>}
            <button className={primary} disabled={createWsMutation.isPending || !workspaceName.safeParse(newWsName).success}>
              {createWsMutation.isPending ? 'Creating…' : 'Create workspace'}
            </button>
          </form>
        </Dialog>
      )}

      {modal?.type === 'scope' && activeConversation && (
        <Dialog title="Select document scope" onClose={close}>
          <div className="space-y-1 p-4">
            <p className="mb-3 text-sm text-muted">No selection searches all indexed documents in this workspace.</p>
            {storedDocs.length === 0 ? (
              <p className="p-2 text-muted">No stored documents available.</p>
            ) : (
              storedDocs.map(doc => (
                <label key={doc.id} className="flex min-h-11 items-center gap-2 rounded-lg px-2 hover:bg-rail">
                  <input
                    className="size-4 accent-[#a44024]"
                    type="checkbox"
                    checked={activeScope.includes(doc.id)}
                    onChange={event => {
                      const next = event.target.checked
                        ? [...activeScope, doc.id].slice(0, 50)
                        : activeScope.filter(id => id !== doc.id)
                      setScopes(prev => ({ ...prev, [activeConversation.id]: next }))
                    }}
                  />
                  <span className="truncate">{doc.original_filename}</span>
                </label>
              ))
            )}
            <button className={`${primary} mt-3`} onClick={close}>Done</button>
          </div>
        </Dialog>
      )}

      {modal?.type === 'search' && (
        <Dialog title="Search conversations" onClose={close}>
          <div className="space-y-3 p-4">
            <input
              autoFocus
              type="search"
              aria-label="Conversation title"
              placeholder="Search by title"
              className={field}
              value={draft}
              onChange={event => setDraft(event.target.value)}
            />
            <div className="max-h-[55dvh] overflow-auto">
              {allConversations
                .filter(item => item.title.toLowerCase().includes(draft.toLowerCase()))
                .map(item => (
                  <Link
                    onClick={close}
                    key={item.id}
                    to={`/app/conversations/${item.id}`}
                    className={`${action} flex justify-start`}
                  >
                    <MessageSquare size={16}/> {item.title}
                  </Link>
                ))}
            </div>
          </div>
        </Dialog>
      )}

      {modal?.type === 'manage' && (
        <Dialog title={modal.conversation.title} onClose={close}>
          <div className="flex flex-wrap gap-2 p-5">
            <button
              className={outline}
              onClick={() => { setDraft(modal.conversation.title); setModal({ type: 'rename', conversation: modal.conversation }) }}
            >
              Rename conversation
            </button>
            <button
              className={`${outline} text-accent`}
              onClick={() => setModal({ type: 'deleteConversation', conversation: modal.conversation })}
            >
              Delete conversation
            </button>
          </div>
        </Dialog>
      )}

      {modal?.type === 'rename' && (
        <Dialog title="Rename conversation" onClose={close}>
          <form
            className="space-y-3 p-5"
            onSubmit={(event: FormEvent) => {
              event.preventDefault()
              if (!conversationTitle.safeParse(draft).success) return
              renameConvMutation.mutate({ id: modal.conversation.id, title: draft })
            }}
          >
            <label className="block space-y-1 font-semibold">
              Title
              <input
                autoFocus
                maxLength={150}
                className={field}
                value={draft}
                onChange={event => setDraft(event.target.value)}
              />
            </label>
            {renameConvMutation.isError && <p role="alert" className="text-sm text-accent">{safeError(renameConvMutation.error)}</p>}
            <button className={primary} disabled={renameConvMutation.isPending || !conversationTitle.safeParse(draft).success}>
              Save title
            </button>
          </form>
        </Dialog>
      )}

      {modal?.type === 'deleteConversation' && (
        <Dialog title="Delete conversation?" onClose={close}>
          <div className="space-y-4 p-5">
            <p>Delete <strong>{modal.conversation.title}</strong> and its persisted turns?</p>
            {deleteConvMutation.isError && <p role="alert" className="text-sm text-accent">{safeError(deleteConvMutation.error)}</p>}
            <div className="flex justify-end gap-2">
              <button className={outline} disabled={deleteConvMutation.isPending} onClick={close}>Cancel</button>
              <button
                className={primary}
                disabled={deleteConvMutation.isPending}
                onClick={() => deleteConvMutation.mutate(modal.conversation.id)}
              >
                {deleteConvMutation.isPending ? 'Deleting…' : 'Delete conversation'}
              </button>
            </div>
          </div>
        </Dialog>
      )}

      {modal?.type === 'removeMember' && (
        <Dialog title="Remove member?" onClose={close}>
          <div className="space-y-4 p-5">
            <p>Remove <strong className="font-mono text-sm">{modal.member.user_id}</strong> from {activeWorkspace.name}?</p>
            {removeMemberMutation.isError && <p role="alert" className="text-sm text-accent">{safeError(removeMemberMutation.error)}</p>}
            <div className="flex justify-end gap-2">
              <button className={outline} disabled={removeMemberMutation.isPending} onClick={close}>Cancel</button>
              <button
                className={primary}
                disabled={removeMemberMutation.isPending}
                onClick={() => removeMemberMutation.mutate(modal.member.user_id)}
              >
                {removeMemberMutation.isPending ? 'Removing…' : 'Remove member'}
              </button>
            </div>
          </div>
        </Dialog>
      )}

      {modal?.type === 'evidence' && (
        <Dialog title="Inspect sources" onClose={close}>
          <div className="h-[min(75dvh,690px)]">{evidencePanel(close)}</div>
        </Dialog>
      )}

      {modal?.type === 'reader' && (
        <Dialog title={modal.filename} onClose={close} wide>
          <Suspense fallback={<p className="p-8 text-muted" role="status">Loading PDF reader…</p>}>
            <PdfReader
              key={`${modal.doc.id}-${modal.page}`}
              bytes={modal.bytes}
              filename={modal.filename}
              initialPage={modal.page}
              onDownload={() => {
                savePdf(new Blob([new Uint8Array(modal.bytes)], { type: 'application/pdf' }), modal.filename)
              }}
            />
          </Suspense>
        </Dialog>
      )}

      {notice && (
        <div role="status" className="fixed right-4 bottom-4 z-20 max-w-[calc(100%-2rem)] rounded-xl border border-line bg-paper px-4 py-3 font-semibold shadow-lg">
          {notice}
        </div>
      )}
    </div>
  )
}
