import { useEffect, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  BookOpen,
  Check,
  ChevronDown,
  Copy,
  ExternalLink,
  FileText,
  Globe2,
  Layers,
  Link2,
  PanelRightClose,
  Plus,
  ScanLine,
  X,
} from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { ApiError, retryDelay, type createApi } from './api'
import {
  isRetryableTurnError,
  quotesForCitation,
  readTurn,
  submitTurn,
  type ConversationSummary,
  type ConversationTurn,
  type SourceCitation,
} from './conversation-api'
import type { DocumentRecord } from './document-api'
import type { Language } from './domain'
import { action, FileIcon, IconButton, outline } from './ui'

const languages = [
  ['auto', 'Auto detect'],
  ['en', 'English'],
  ['bn', 'Bengali'],
  ['hi', 'Hindi'],
] as const

const turnErrorCopy: Record<string, string> = {
  GENERATION_FAILED: 'DocuMind could not produce a verified answer for this question.',
  GENERATION_UNAVAILABLE: 'The answer service is temporarily unavailable. You can retry safely.',
  GENERATION_TIMEOUT: 'The request timed out before finishing. You can retry safely.',
  TURN_LEASE_EXPIRED: 'Processing expired before completion. You can submit a new request.',
  SOURCE_UNAVAILABLE: 'This answer is no longer available because its source evidence changed or became unavailable.',
  SOURCE_DELETED: 'This answer is no longer available because a cited document was deleted.',
}

type PendingSubmission = {
  clientRequestId: string
  query: string
  language: Language
  documentIds: string[]
  errorMessage: string
  retryable: boolean
}

function CiteChip({
  citation,
  active,
  onSelect,
}: {
  citation: SourceCitation
  active: boolean
  onSelect: (id: string) => void
}) {
  return (
    <button
      type="button"
      aria-label={`Inspect citation ${citation.citation_id}, page ${citation.page_number}`}
      aria-pressed={active}
      onClick={() => onSelect(citation.citation_id)}
      className="ml-1 inline-flex min-h-11 min-w-9 items-center justify-center align-middle font-mono text-xs font-semibold text-accent"
    >
      <span
        className={`grid h-6 min-w-7 place-items-center rounded-[5px] border px-1 ${
          active
            ? 'border-accent/40 bg-tint'
            : 'border-transparent bg-rail hover:border-accent/40'
        }`}
      >
        {citation.citation_id}
      </span>
    </button>
  )
}

function TurnAnswer({
  turn,
  selectedCitationId,
  onSelectCitation,
  onRetry,
  disableRetry,
}: {
  turn: ConversationTurn
  selectedCitationId?: string
  onSelectCitation: (turn: ConversationTurn, citationId: string) => void
  onRetry: (turn: ConversationTurn) => void
  disableRetry: boolean
}) {
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)

  const copyAnswer = async () => {
    if (!turn.response?.answer) return
    try {
      await navigator.clipboard.writeText(turn.response.answer)
      setCopied(true)
      setCopyError(false)
    } catch {
      setCopyError(true)
    }
  }

  const citations = turn.status === 'answered' && turn.response ? turn.response.citations : []

  return (
    <article className="mt-5 mb-6 sm:mt-7">
      <div className="mb-3 flex items-center gap-2.5">
        <span className="grid size-8 shrink-0 place-items-center rounded-[9px] bg-tint text-accent">
          <ScanLine size={17} strokeWidth={1.8}/>
        </span>
        <span className="font-display text-[15px] font-extrabold">DocuMind AI</span>
        {turn.status === 'answered' && (
          <>
            <span aria-hidden="true" className="size-1 rounded-full bg-muted/50"/>
            <span className="text-sm text-muted">Source-grounded answer</span>
          </>
        )}
      </div>

      <div className="sm:pl-[42px]">
        {turn.status === 'processing' && (
          <div role="status" className="rounded-xl border border-line bg-paper p-4 leading-6 text-muted">
            <span className="mr-2 inline-block size-2 animate-pulse rounded-full bg-accent"/>
            Searching authorized documents and verifying supporting evidence…
          </div>
        )}

        {turn.status === 'insufficient_evidence' && (
          <div role="status" className="rounded-xl border border-line bg-paper p-4 leading-6 text-muted">
            <p>I could not find enough verified evidence in the selected documents.</p>
            <p className="mt-2">Try rephrasing your question or adjusting the document scope.</p>
          </div>
        )}

        {turn.status === 'redacted' && (
          <div role="status" className="rounded-xl border border-line bg-paper p-4 leading-6 text-muted">
            {turnErrorCopy[turn.error_code ?? 'SOURCE_UNAVAILABLE']}
          </div>
        )}

        {turn.status === 'failed' && (
          <div role="alert" className="rounded-xl border border-line bg-paper p-4 leading-6 text-muted">
            <p>{turnErrorCopy[turn.error_code ?? 'GENERATION_FAILED']}</p>
            {(turn.error_code === 'GENERATION_UNAVAILABLE' || turn.error_code === 'GENERATION_TIMEOUT') && (
              <button
                type="button"
                className={`${outline} mt-3`}
                disabled={disableRetry}
                onClick={() => onRetry(turn)}
              >
                Ask again
              </button>
            )}
          </div>
        )}

        {turn.status === 'answered' && turn.response && (
          <>
            <div className="space-y-3 overflow-x-auto leading-7 [&_h2]:font-bold [&_li]:ml-5 [&_li]:list-disc">
              <Markdown
                skipHtml
                remarkPlugins={[remarkGfm]}
                components={{
                  a: ({ children }) => <span>{children}</span>,
                  img: () => null,
                  p: ({ children }) => (
                    <p>
                      {Array.isArray(children)
                        ? children.map((child, i) =>
                            typeof child === 'string'
                              ? child.split(/(\[S(?:[1-9]|1[0-9]|20)\])/).map((part, k) => {
                                  const match = /^\[(S(?:[1-9]|1[0-9]|20))\]$/.exec(part)
                                  const source = match && citations.find(c => c.citation_id === match[1])
                                  return source ? (
                                    <CiteChip
                                      key={`${i}-${k}`}
                                      citation={source}
                                      active={selectedCitationId === source.citation_id}
                                      onSelect={cid => onSelectCitation(turn, cid)}
                                    />
                                  ) : part
                                })
                              : child,
                          )
                        : typeof children === 'string'
                          ? children.split(/(\[S(?:[1-9]|1[0-9]|20)\])/).map((part, k) => {
                              const match = /^\[(S(?:[1-9]|1[0-9]|20))\]$/.exec(part)
                              const source = match && citations.find(c => c.citation_id === match[1])
                              return source ? (
                                <CiteChip
                                  key={k}
                                  citation={source}
                                  active={selectedCitationId === source.citation_id}
                                  onSelect={cid => onSelectCitation(turn, cid)}
                                />
                              ) : part
                            })
                          : children}
                    </p>
                  ),
                }}
              >
                {turn.response.answer ?? ''}
              </Markdown>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-2">
              <IconButton label={copied ? 'Answer copied' : 'Copy answer'} onClick={() => void copyAnswer()}>
                {copied ? <Check size={17}/> : <Copy size={16}/>}
              </IconButton>
              {copyError && <span role="status" className="text-sm text-accent">Clipboard unavailable.</span>}
              {citations.length > 0 && (
                <button
                  type="button"
                  onClick={() => onSelectCitation(turn, citations[0].citation_id)}
                  className={`${action} max-w-full justify-start text-muted`}
                >
                  <Link2 size={16} className="shrink-0 text-accent"/>
                  <span className="truncate">{citations[0].original_filename}</span>
                  <span className="shrink-0 rounded-md bg-rail px-2 py-1 font-mono text-xs">
                    {citations.length} {citations.length === 1 ? 'citation' : 'citations'}
                  </span>
                </button>
              )}
            </div>
          </>
        )}
      </div>
    </article>
  )
}

export function ConnectedConversationView({
  workspaceId,
  conversation,
  turns,
  hasOlder,
  loadingOlder,
  onLoadOlder,
  docs,
  scope,
  setScope,
  selectedCitation,
  onSelectCitation,
  onOpenScope,
  onTurnUpdated,
  request,
}: {
  workspaceId: string
  conversation: ConversationSummary
  turns: ConversationTurn[]
  hasOlder: boolean
  loadingOlder: boolean
  onLoadOlder: () => void
  docs: DocumentRecord[]
  scope: string[]
  setScope: (next: string[]) => void
  selectedCitation?: { turnId: string; citationId: string }
  onSelectCitation: (turn: ConversationTurn, citationId: string) => void
  onOpenScope: () => void
  onTurnUpdated: (turn: ConversationTurn) => void
  request: ReturnType<typeof createApi>
}) {
  const [question, setQuestion] = useState('')
  const [language, setLanguage] = useState<Language>('auto')
  const [submitting, setSubmitting] = useState(false)
  const [pendingFailure, setPendingFailure] = useState<PendingSubmission | null>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const abortRef = useRef<AbortController | null>(null)
  const pollAbortRef = useRef<AbortController | null>(null)

  const processingTurn = turns.find(turn => turn.status === 'processing')
  const busy = submitting || Boolean(processingTurn)

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
      pollAbortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    if (turns.length) {
      const el = bodyRef.current
      if (el && typeof el.scrollTo === 'function') {
        el.scrollTo({ top: el.scrollHeight })
      }
    }
  }, [turns.length, processingTurn?.id])

  // Poll any processing turn until terminal status, unmount, workspace or identity change.
  useEffect(() => {
    if (!processingTurn) return
    const controller = new AbortController()
    pollAbortRef.current = controller
    let cancelled = false

    const poll = async () => {
      const deadline = Date.now() + 180_000
      let delay = 1500
      for (let attempt = 0; attempt < 90 && !cancelled && Date.now() < deadline; attempt++) {
        await new Promise<void>(resolve => {
          const timer = setTimeout(resolve, delay)
          controller.signal.addEventListener('abort', () => {
            clearTimeout(timer)
            resolve()
          }, { once: true })
        })
        if (cancelled || controller.signal.aborted) return
        try {
          const result = await readTurn(
            request,
            workspaceId,
            conversation.id,
            processingTurn.id,
            controller.signal,
          )
          if (cancelled) return
          onTurnUpdated(result.data)
          if (result.data.status !== 'processing') return
          delay = Math.min(5000, retryDelay(result.retryAfter))
        } catch {
          delay = Math.min(8000, Math.round(delay * 1.5))
        }
      }
    }

    void poll()
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [processingTurn?.id, workspaceId, conversation.id, request, onTurnUpdated])

  async function executeSubmit(params: {
    clientRequestId: string
    query: string
    language: Language
    documentIds: string[]
  }) {
    if (busy) return
    setSubmitting(true)
    setPendingFailure(null)
    const controller = new AbortController()
    abortRef.current = controller

    try {
      const result = await submitTurn(
        request,
        workspaceId,
        conversation.id,
        params,
        controller.signal,
      )
      setQuestion('')
      onTurnUpdated(result.data)
    } catch (error) {
      if (controller.signal.aborted) return
      const message = error instanceof ApiError
        ? error.message
        : 'Unable to submit this question. You can retry safely.'
      setPendingFailure({
        ...params,
        errorMessage: message,
        retryable: isRetryableTurnError(error),
      })
    } finally {
      setSubmitting(false)
    }
  }

  const handleSubmit = () => {
    const trimmed = question.trim()
    if (!trimmed || trimmed.length > 4000 || busy) return
    void executeSubmit({
      clientRequestId: crypto.randomUUID(),
      query: trimmed,
      language,
      documentIds: scope,
    })
  }

  const scopedDocs = docs.filter(doc => scope.includes(doc.id))

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col bg-canvas" aria-label="Conversation">
      <div ref={bodyRef} className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:thin]">
        <div className="mx-auto w-full max-w-[820px] px-4 pt-7 sm:px-8 lg:px-10 lg:pt-8 2xl:px-12">
          <div className="mb-2 flex items-center gap-2 font-mono text-xs font-medium tracking-[.13em] text-accent uppercase">
            <span className="h-px w-4 bg-accent"/> Research conversation
          </div>
          <h1 className="font-display text-[30px] leading-tight font-extrabold tracking-[-.05em] sm:text-[36px]">
            {conversation.title}
          </h1>
          <button
            type="button"
            onClick={onOpenScope}
            className="mt-2 flex min-h-11 max-w-full items-center gap-2 text-left text-sm font-medium text-muted hover:text-accent"
          >
            <span className="grid size-6 shrink-0 place-items-center rounded-md bg-tint text-accent">
              <Layers size={13}/>
            </span>
            <span className="truncate">
              {scopedDocs.length === 1
                ? scopedDocs[0].original_filename
                : scope.length > 1
                  ? `${scope.length} selected documents`
                  : 'All workspace documents'}
            </span>
            <ChevronDown size={14} className="shrink-0"/>
          </button>

          <div className="mt-3 border-t border-line pt-5">
            {hasOlder && (
              <div className="mb-5 text-center">
                <button
                  type="button"
                  className={outline}
                  disabled={loadingOlder}
                  onClick={onLoadOlder}
                >
                  {loadingOlder ? 'Loading earlier turns…' : 'Load earlier turns'}
                </button>
              </div>
            )}

            {turns.length === 0 && !submitting && !pendingFailure && (
              <div className="mx-auto max-w-md py-10 text-center">
                <span className="mx-auto mb-4 grid size-14 place-items-center rounded-2xl bg-tint text-accent">
                  <BookOpen size={25}/>
                </span>
                <h2 className="font-display text-2xl font-extrabold">Start with a question</h2>
                <p className="mt-2 leading-6 text-muted">
                  Choose optional document filters below, pick your answer language, and ask a question grounded in your indexed PDFs.
                </p>
              </div>
            )}

            {turns.map(turn => (
              <div key={turn.id}>
                <div className="ml-auto w-fit max-w-[88%] sm:max-w-[79%]">
                  <div className="mb-1.5 text-right font-mono text-xs font-medium tracking-wider text-muted uppercase">
                    You
                  </div>
                  <p className="rounded-2xl rounded-tr-sm border border-accent/15 bg-tint px-4 py-3 text-[15px] leading-6 break-words">
                    {turn.question}
                  </p>
                </div>
                <TurnAnswer
                  turn={turn}
                  selectedCitationId={selectedCitation?.turnId === turn.id ? selectedCitation.citationId : undefined}
                  onSelectCitation={onSelectCitation}
                  disableRetry={busy}
                  onRetry={failed => {
                    void executeSubmit({
                      clientRequestId: crypto.randomUUID(),
                      query: failed.question,
                      language: failed.answer_language,
                      documentIds: scope,
                    })
                  }}
                />
              </div>
            ))}

            {submitting && (
              <div role="status" className="mb-6 rounded-xl border border-line bg-paper p-4 text-muted">
                <span className="mr-2 inline-block size-2 animate-pulse rounded-full bg-accent"/>
                Submitting question and waiting for verified evidence…
              </div>
            )}

            {pendingFailure && (
              <div role="alert" className="mb-6 space-y-3 rounded-xl border border-accent/30 bg-paper p-4">
                <p className="text-sm font-semibold text-accent">{pendingFailure.errorMessage}</p>
                <p className="text-sm text-muted">
                  Question: “{pendingFailure.query}”
                </p>
                <div className="flex flex-wrap gap-2">
                  {pendingFailure.retryable && (
                    <button
                      type="button"
                      className={outline}
                      disabled={busy}
                      onClick={() => void executeSubmit(pendingFailure)}
                    >
                      Retry with same request ID
                    </button>
                  )}
                  <button
                    type="button"
                    className={action}
                    onClick={() => setPendingFailure(null)}
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="mx-auto w-full max-w-[820px] px-4 pb-3 sm:px-8 lg:px-10 2xl:px-12">
        <form
          onSubmit={event => {
            event.preventDefault()
            handleSubmit()
          }}
          className="rounded-xl border border-line bg-paper p-2 shadow-[0_3px_14px_#2520170b] focus-within:border-accent/60"
        >
          <textarea
            aria-label="Ask a question about your documents"
            placeholder="Ask a question about your documents…"
            rows={1}
            maxLength={4000}
            value={question}
            disabled={busy}
            onChange={event => setQuestion(event.target.value)}
            onKeyDown={event => {
              if (
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                window.matchMedia('(pointer: fine)').matches
              ) {
                event.preventDefault()
                handleSubmit()
              }
            }}
            className="block min-h-11 w-full resize-y rounded-lg px-2.5 py-3 text-[15px] placeholder:text-muted focus-visible:outline-none disabled:opacity-60"
          />

          <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 px-0.5">
            {scopedDocs.length === 1 && (
              <button
                type="button"
                onClick={() => setScope([])}
                title="Remove selected document filter"
                aria-label={`Remove ${scopedDocs[0].original_filename} filter`}
                className="flex min-h-11 max-w-[46%] items-center gap-2 rounded-lg bg-rail px-2.5 text-muted hover:text-accent"
              >
                <FileText size={14} className="shrink-0"/>
                <span className="truncate">{scopedDocs[0].original_filename.replace(/\.pdf$/i, '')}</span>
                <X size={14} className="shrink-0"/>
              </button>
            )}
            <IconButton label="Select document scope" onClick={onOpenScope}>
              <Plus size={18}/>
            </IconButton>
            <label className="flex min-h-11 items-center gap-1 rounded-lg px-1 text-muted">
              <Globe2 size={15} aria-hidden="true"/>
              <select
                aria-label="Answer language"
                value={language}
                onChange={event => setLanguage(event.target.value as Language)}
                className="min-h-11 max-w-28 bg-paper text-sm"
              >
                {languages.map(([id, label]) => (
                  <option key={id} value={id}>{label}</option>
                ))}
              </select>
            </label>
            {question.length >= 3600 && (
              <span role="status" className="font-mono text-xs text-muted">{question.length}/4000</span>
            )}
            <button
              type="submit"
              aria-label="Send question"
              disabled={!question.trim() || busy}
              className="ml-auto grid size-11 shrink-0 place-items-center rounded-lg bg-[#a44024] text-white hover:bg-[#86331d] disabled:bg-rail disabled:text-muted"
            >
              <ArrowUp size={20}/>
            </button>
          </div>
        </form>
        <p className="mt-2.5 text-center text-sm text-muted">
          <span className="hidden lg:inline">Enter to send · Shift+Enter for a new line · </span>
          Always verify important details in the original PDF.
        </p>
      </div>
    </section>
  )
}

export function ConnectedEvidencePanel({
  turn,
  citation,
  onSelectCitation,
  onClose,
  onOpenPdfPage,
  openingPdf,
}: {
  turn?: ConversationTurn
  citation?: SourceCitation
  onSelectCitation: (citationId: string) => void
  onClose: () => void
  onOpenPdfPage: (documentId: string, filename: string, pageNumber: number) => void
  openingPdf: boolean
}) {
  const [tab, setTab] = useState<'evidence' | 'all'>('evidence')
  const sources = turn?.status === 'answered' && turn.response ? turn.response.citations : []
  const quotes = turn && citation ? quotesForCitation(turn, citation.citation_id) : []
  const activeIndex = citation ? sources.findIndex(item => item.citation_id === citation.citation_id) : -1

  return (
    <section className="flex h-full min-h-0 flex-col bg-paper" aria-label="Source evidence">
      <div className="flex items-center justify-between gap-2 px-4 pt-3 xl:px-5">
        <div className="flex items-center gap-2.5">
          <span className="grid size-8 place-items-center rounded-lg bg-tint text-accent">
            <BookOpen size={16}/>
          </span>
          <h2 className="font-display text-lg font-extrabold tracking-[-.035em]">Source evidence</h2>
        </div>
        <IconButton label="Close source evidence" onClick={onClose}>
          <PanelRightClose size={18}/>
        </IconButton>
      </div>

      <div className="flex gap-5 border-b border-line px-4 xl:px-5" aria-label="Source views">
        <button
          type="button"
          aria-pressed={tab === 'evidence'}
          onClick={() => setTab('evidence')}
          className={`min-h-11 border-b-2 text-sm font-semibold ${
            tab === 'evidence' ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          Selected citation
        </button>
        <button
          type="button"
          aria-pressed={tab === 'all'}
          onClick={() => setTab('all')}
          className={`min-h-11 border-b-2 text-sm font-semibold ${
            tab === 'all' ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-ink'
          }`}
        >
          All sources ({sources.length})
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-5 pb-4 [scrollbar-width:thin] xl:px-5">
        {!citation || !turn ? (
          <div className="grid justify-items-center gap-3 px-3 py-12 text-center text-muted">
            <BookOpen size={25}/>
            <p>Select a citation chip on a grounded answer to inspect the exact quotation and source page.</p>
          </div>
        ) : tab === 'all' ? (
          <div className="space-y-2">
            {sources.map(source => (
              <button
                type="button"
                key={source.citation_id}
                onClick={() => {
                  onSelectCitation(source.citation_id)
                  setTab('evidence')
                }}
                className={`${outline} w-full justify-start text-left`}
              >
                <span className="font-mono text-xs text-accent">{source.citation_id}</span>
                <span className="truncate">{source.original_filename}</span>
                <span className="ml-auto shrink-0 font-mono text-xs text-muted">p. {source.page_number}</span>
              </button>
            ))}
          </div>
        ) : (
          <>
            <div className="flex items-center gap-3">
              <FileIcon/>
              <div className="min-w-0">
                <h3 className="font-display text-[15px] leading-5 font-extrabold break-words">
                  {citation.original_filename}
                </h3>
                <p className="mt-1 font-mono text-xs text-muted">
                  Page {citation.page_number} · {citation.text_source.toUpperCase()} · {citation.normalization_status}
                </p>
              </div>
            </div>

            <div className="mt-4 space-y-3 rounded-xl border border-line bg-canvas p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 font-mono text-xs font-semibold tracking-[.08em] text-accent uppercase">
                  <span className="grid h-6 min-w-7 place-items-center rounded-md bg-tint px-1">
                    {citation.citation_id}
                  </span>
                  Exact quotation
                </span>
                <span className="font-mono text-xs text-muted">p. {citation.page_number}</span>
              </div>

              {quotes.map((quote, idx) => (
                <blockquote key={idx} className="border-l-2 border-accent/55 pl-3 text-sm leading-[1.65]">
                  “{quote}”
                </blockquote>
              ))}
            </div>

            <button
              type="button"
              disabled={openingPdf}
              onClick={() => onOpenPdfPage(citation.document_id, citation.original_filename, citation.page_number)}
              className="mt-4 flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-line font-semibold text-accent hover:bg-tint disabled:opacity-50"
            >
              {openingPdf ? 'Loading verified PDF…' : `Open page ${citation.page_number}`}
              <ExternalLink size={14}/>
            </button>

            <div className="mt-3 flex items-center justify-between gap-2">
              <IconButton
                label="Previous citation"
                disabled={activeIndex <= 0}
                onClick={() => {
                  const prev = sources[activeIndex - 1]
                  if (prev) onSelectCitation(prev.citation_id)
                }}
              >
                <ArrowLeft size={16}/>
              </IconButton>
              <span className="font-mono text-xs text-muted">
                Citation {activeIndex + 1} of {sources.length}
              </span>
              <IconButton
                label="Next citation"
                disabled={activeIndex < 0 || activeIndex >= sources.length - 1}
                onClick={() => {
                  const next = sources[activeIndex + 1]
                  if (next) onSelectCitation(next.citation_id)
                }}
              >
                <ArrowRight size={16}/>
              </IconButton>
            </div>
          </>
        )}
      </div>

      <div className="flex items-center gap-2 border-t border-line px-4 py-3 text-sm text-muted xl:px-5">
        <ArrowDown size={15} className="shrink-0 text-accent"/> Follow citations back to the original PDF.
      </div>
    </section>
  )
}
