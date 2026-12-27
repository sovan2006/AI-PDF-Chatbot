import { useState, useEffect, useRef } from 'react'
import {
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import {
  UploadCloud,
  RefreshCw,
  Download,
  Trash2,
  Search,
  ArrowDownUp,
  ArrowUpRight,
  MessageSquarePlus,
} from 'lucide-react'
import { ApiError, type createApi } from './api'
import { Dialog, FileIcon, field, outline, primary } from './ui'
import { DocumentProcessing } from './DocumentProcessing'
import {
  listDocuments,
  uploadDocument,
  validateUpload,
  downloadDocument,
  deleteDocument,
  savePdf,
  type DocumentRecord,
  type DocumentSort,
  type DocumentStatus,
} from './document-api'

type Props = {
  subject: string
  workspaceId: string
  role: 'owner' | 'admin' | 'member' | 'viewer'
  request: ReturnType<typeof createApi>
  onOpenPdf?: (doc: DocumentRecord, page?: number) => void
  onAsk?: (doc: DocumentRecord) => void
  showUpload?: boolean
}

export function ConnectedDocuments({
  subject,
  workspaceId,
  role,
  request,
  onOpenPdf,
  onAsk,
  showUpload = true,
}: Props) {
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState('')
  const [offset, setOffset] = useState(0)
  const [searchDraft, setSearchDraft] = useState('')
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<DocumentStatus | ''>('')
  const [sort, setSort] = useState<DocumentSort>('newest')
  const [dragActive, setDragActive] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState<DocumentRecord | null>(null)

  const canUpload = role !== 'viewer'
  const canDelete = role === 'owner' || role === 'admin'

  const queryKey = [
    'connected-documents',
    subject,
    workspaceId,
  ]

  useEffect(() => {
    const timer = setTimeout(() => {
      const next = searchDraft.trim()
      setSearch(previous => {
        if (previous !== next) setOffset(0)
        return next
      })
    }, 250)
    return () => clearTimeout(timer)
  }, [searchDraft])

  const documents = useQuery({
    queryKey: [...queryKey, offset, search, statusFilter, sort],
    queryFn: ({ signal }) =>
      listDocuments(
        request,
        workspaceId,
        {
          offset,
          search: search || undefined,
          status: statusFilter || undefined,
          sort,
        },
        signal,
      ),
    retry: false,
  })

  const upload = useMutation({
    mutationFn: (selected: File) =>
      uploadDocument(request, workspaceId, selected),
    retry: false,
    onSuccess: async () => {
      setFile(null)
      setOffset(0)
      setError('')
      await client.invalidateQueries({ queryKey })
      await client.invalidateQueries({
        queryKey: ['document-processing', subject, workspaceId],
      })
    },
  })

  const controller = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => controller.current?.abort()
  }, [])

  const download = useMutation({
    mutationFn: async (doc: DocumentRecord) => {
      const current = new AbortController()
      controller.current = current

      const blob = await downloadDocument(
        request,
        workspaceId,
        doc,
        current.signal,
      )

      current.signal.throwIfAborted()

      savePdf(blob, doc.original_filename)
    },
    retry: false,
  })

  const remove = useMutation({
    mutationFn: (id: string) =>
      deleteDocument(request, workspaceId, id),
    retry: false,
    onSuccess: async () => {
      setConfirmDelete(null)
      setOffset(0)
      await client.invalidateQueries({ queryKey })
      await client.invalidateQueries({
        queryKey: ['document-processing', subject, workspaceId],
      })
    },
  })

  const busy =
    upload.isPending ||
    download.isPending ||
    remove.isPending

  function chooseFile(selected?: File) {
    if (!selected || busy || !canUpload) return

    upload.reset()

    const validation = validateUpload(selected)

    setError(validation ?? '')
    setFile(validation ? null : selected)
  }

  function handleRefresh() {
    // Allow retry after refreshing following a failed upload.
    if (upload.isError) upload.reset()
    void documents.refetch()
    void client.invalidateQueries({
      queryKey: ['document-processing', subject, workspaceId],
    })
  }

  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-display text-xl font-bold">
          Document library
        </h3>

        <button
          className={outline}
          disabled={documents.isFetching}
          onClick={handleRefresh}
        >
          <RefreshCw size={16}/>
          Refresh
        </button>
      </div>

      {canUpload && showUpload && (
        <div
          className={`space-y-3 rounded-xl border border-dashed p-5 transition-colors ${
            dragActive ? 'border-accent bg-tint' : 'border-line bg-paper'
          }`}
          onDragOver={event => {
            event.preventDefault()
            setDragActive(true)
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={event => {
            event.preventDefault()
            setDragActive(false)
            chooseFile(event.dataTransfer.files[0])
          }}
        >
          <UploadCloud size={28} className="text-accent"/>

          <p className="font-semibold">
            Upload a PDF
          </p>

          <p className="text-sm text-muted">
            Drag and drop a PDF or choose a file. Maximum 25 MiB.
          </p>

          <input
            type="file"
            aria-label="Choose PDF"
            accept=".pdf,application/pdf"
            disabled={upload.isPending}
            onChange={event => {
              chooseFile(event.currentTarget.files?.[0])
              event.currentTarget.value = ''
            }}
          />

          {file && (
            <p className="break-all text-sm">
              Selected: {file.name} ({(file.size / 1024).toFixed(1)} KiB)
            </p>
          )}

          {error && <p role="alert" className="text-sm text-accent">{error}</p>}

          {upload.isError && (
            <div role="alert" className="space-y-2 text-sm text-accent">
              <p>
                {upload.error instanceof ApiError
                  ? upload.error.message
                  : 'Upload could not be verified.'}
                {' '}Refresh the library before retrying.
              </p>
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              className={primary}
              disabled={!file || busy}
              onClick={() => {
                if (file && canUpload && !upload.isPending) {
                  upload.reset()
                  upload.mutate(file)
                }
              }}
            >
              {upload.isPending ? 'Uploading and validating…' : upload.isError ? 'Retry upload' : 'Upload PDF'}
            </button>
          </div>

          {upload.isSuccess && (
            <p role="status" className="text-sm font-medium text-emerald-700 dark:text-emerald-400">
              PDF uploaded successfully and queued for ingestion.
            </p>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <label className="relative min-w-44 flex-1">
          <Search size={16} className="pointer-events-none absolute top-3.5 left-3 text-muted"/>
          <input
            className={`${field} pl-9`}
            type="search"
            maxLength={150}
            placeholder="Search documents"
            aria-label="Search documents"
            value={searchDraft}
            onChange={event => setSearchDraft(event.target.value)}
          />
        </label>

        <select
          aria-label="Filter by status"
          className={`${field} w-auto`}
          value={statusFilter}
          onChange={event => {
            setStatusFilter(event.target.value as DocumentStatus | '')
            setOffset(0)
          }}
        >
          <option value="">All statuses</option>
          <option value="stored">Stored</option>
          <option value="pending">Pending</option>
          <option value="failed">Failed</option>
          <option value="deleting">Deleting</option>
        </select>

        <label className="flex items-center gap-1.5 text-muted">
          <ArrowDownUp size={15} aria-hidden="true"/>
          <select
            aria-label="Sort documents"
            className={`${field} w-auto`}
            value={sort}
            onChange={event => {
              setSort(event.target.value as DocumentSort)
              setOffset(0)
            }}
          >
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="name_asc">Name A–Z</option>
            <option value="size_desc">Largest first</option>
          </select>
        </label>
      </div>

      {download.isPending && (
        <p role="status" className="text-sm text-muted">Downloading and verifying PDF…</p>
      )}

      {download.isError && (
        <p role="alert" className="text-sm text-accent">
          {download.error instanceof ApiError
            ? download.error.message
            : 'The PDF could not be securely downloaded.'}
        </p>
      )}

      {download.isSuccess && (
        <p role="status" className="text-sm text-muted">Verified PDF download initiated.</p>
      )}

      {remove.isPending && (
        <p role="status" className="text-sm text-muted">Deleting document…</p>
      )}

      {remove.isError && (
        <p role="alert" className="text-sm text-accent">
          {remove.error instanceof ApiError
            ? remove.error.message
            : 'Deletion could not be verified.'}
          {' '}Refresh the library before retrying.
        </p>
      )}

      {remove.isSuccess && (
        <p role="status" className="text-sm text-muted">Document deleted.</p>
      )}

      {documents.isPending && (
        <div role="status" className="space-y-2">
          <div className="h-20 animate-pulse rounded-xl border border-line bg-paper"/>
          <div className="h-20 animate-pulse rounded-xl border border-line bg-paper"/>
        </div>
      )}

      {documents.isError && (
        <div role="alert" className="rounded-xl border border-line bg-paper p-5 text-sm">
          <p className="text-accent">
            {documents.error instanceof ApiError
              ? documents.error.message
              : 'Unable to load documents.'}
          </p>
        </div>
      )}

      {documents.isSuccess && (
        <>
          {!documents.data.items.length && (
            <p className="rounded-xl border border-dashed border-line bg-paper p-6 text-muted">
              {search || statusFilter
                ? 'No documents match your current search or filter.'
                : 'No documents in this workspace yet.'}
            </p>
          )}

          <ul className="space-y-3">
            {documents.data.items.map(document => (
              <li
                key={document.id}
                className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-paper p-4"
              >
                <FileIcon/>

                <div className="min-w-0 flex-1">
                  <p className="break-words font-semibold">
                    {document.original_filename}
                  </p>

                  <p className="text-sm text-muted">
                    {(document.size_bytes / 1024).toFixed(1)} KiB
                    {' · '}
                    {new Date(document.created_at).toLocaleDateString()}
                    {' · '}
                    <span className="capitalize">{document.status}</span>
                  </p>
                </div>

                {onOpenPdf && (
                  <button
                    className={outline}
                    title="Open PDF"
                    aria-label={`Open ${document.original_filename}`}
                    disabled={busy || document.status !== 'stored'}
                    onClick={() => onOpenPdf(document, 1)}
                  >
                    <ArrowUpRight size={17}/>
                    <span className="hidden sm:inline">Open</span>
                  </button>
                )}

                {onAsk && (
                  <button
                    className={outline}
                    title="Ask about this PDF"
                    aria-label={`Ask about ${document.original_filename}`}
                    disabled={busy || document.status !== 'stored'}
                    onClick={() => onAsk(document)}
                  >
                    <MessageSquarePlus size={17}/>
                  </button>
                )}

                <button
                  className={outline}
                  title="Download PDF"
                  aria-label={`Download ${document.original_filename}`}
                  disabled={busy || document.status !== 'stored'}
                  onClick={() => download.mutate(document)}
                >
                  <Download size={17}/>
                </button>

                {canDelete && (
                  <button
                    className={outline}
                    title="Delete PDF"
                    aria-label={`Delete ${document.original_filename}`}
                    disabled={busy}
                    onClick={() => setConfirmDelete(document)}
                  >
                    <Trash2 size={17}/>
                  </button>
                )}

                <DocumentProcessing
                  subject={subject}
                  workspaceId={workspaceId}
                  documentId={document.id}
                  request={request}
                />
              </li>
            ))}
          </ul>

          <div className="flex gap-2">
            {offset > 0 && (
              <button
                className={outline}
                onClick={() => setOffset(Math.max(0, offset - 20))}
              >
                Previous
              </button>
            )}

            {documents.data.has_more && offset < 10000 && (
              <button
                className={outline}
                onClick={() => setOffset(offset + 20)}
              >
                Next
              </button>
            )}
          </div>
        </>
      )}

      {confirmDelete && (
        <Dialog title="Delete document?" onClose={() => !remove.isPending && setConfirmDelete(null)}>
          <div className="space-y-4 p-5">
            <p className="leading-6">
              Permanently delete <strong>{confirmDelete.original_filename}</strong>?
              Answers that cite this document will be redacted. This cannot be undone.
            </p>
            <div className="flex justify-end gap-2">
              <button
                className={outline}
                disabled={remove.isPending}
                onClick={() => setConfirmDelete(null)}
              >
                Cancel
              </button>
              <button
                className={primary}
                disabled={remove.isPending}
                onClick={() => remove.mutate(confirmDelete.id)}
              >
                {remove.isPending ? 'Deleting…' : 'Delete document'}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </section>
  )
}
