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
} from 'lucide-react'
import { ApiError, type createApi } from './api'
import { FileIcon, outline, primary } from './ui'
import {
  listDocuments,
  uploadDocument,
  validateUpload,
  downloadDocument,
  deleteDocument,
  savePdf,
  type DocumentRecord,
} from './document-api'

type Props = {
  subject: string
  workspaceId: string
  role: 'owner' | 'admin' | 'member' | 'viewer'
  request: ReturnType<typeof createApi>
}

export function ConnectedDocuments({
  subject,
  workspaceId,
  role,
  request,
}: Props) {
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState('')
  const [offset, setOffset] = useState(0)

  const canUpload = role !== 'viewer'

  const queryKey = [
    'connected-documents',
    subject,
    workspaceId,
  ]

  const documents = useQuery({
    queryKey: [...queryKey, offset],
    queryFn: ({ signal }) =>
      listDocuments(request, workspaceId, offset, signal),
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
    },
  })

  const controller = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => controller.current?.abort()
  }, [])

  const canDelete = role === 'owner' || role === 'admin'

  const download = useMutation({
    mutationFn: async (document: DocumentRecord) => {
      const current = new AbortController()
      controller.current = current

      const blob = await downloadDocument(
        request,
        workspaceId,
        document,
        current.signal,
      )

      current.signal.throwIfAborted()

      savePdf(blob, document.original_filename)
    },
    retry: false,
  })

  const remove = useMutation({
    mutationFn: (id: string) =>
      deleteDocument(request, workspaceId, id),
    retry: false,
    onSuccess: async () => {
      setOffset(0)
      await client.invalidateQueries({ queryKey })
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

  return (
    <section className="mt-6 space-y-4 border-t border-line pt-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-display text-xl font-bold">
          Document library
        </h3>

        <button
          className={outline}
          disabled={documents.isFetching}
          onClick={() => void documents.refetch()}
        >
          <RefreshCw size={16}/>
          Refresh
        </button>
      </div>

      {canUpload && (
        <div
          className="space-y-3 rounded-xl border border-dashed border-line p-5"
          onDragOver={event => event.preventDefault()}
          onDrop={event => {
            event.preventDefault()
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
              Selected: {file.name}
            </p>
          )}

          {error && <p role="alert">{error}</p>}

          {upload.isError && (
            <p role="alert">
              {upload.error instanceof ApiError
                ? upload.error.message
                : 'Upload could not be verified.'}
              {' '}Refresh the library before retrying.
            </p>
          )}

          <button
            className={primary}
            disabled={!file || busy || upload.isError}
            onClick={() => {
              if (file && canUpload && !upload.isPending) {
                upload.mutate(file)
              }
            }}
          >
            {upload.isPending ? 'Uploading and validating…' : 'Upload PDF'}
          </button>

          {upload.isSuccess && (
            <p role="status">PDF uploaded successfully.</p>
          )}
        </div>
      )}

      {download.isPending && (
        <p role="status">Downloading and verifying PDF…</p>
      )}

      {download.isError && (
        <p role="alert">
          {download.error instanceof ApiError
            ? download.error.message
            : 'The PDF could not be securely downloaded.'}
        </p>
      )}

      {download.isSuccess && (
        <p role="status">Verified PDF download initiated.</p>
      )}

      {remove.isPending && (
        <p role="status">Deleting document…</p>
      )}

      {remove.isError && (
        <p role="alert">
          {remove.error instanceof ApiError
            ? remove.error.message
            : 'Deletion could not be verified.'}
          {' '}Refresh the library before retrying.
        </p>
      )}

      {remove.isSuccess && (
        <p role="status">Document deleted.</p>
      )}

      {documents.isPending && (
        <p role="status">Loading documents…</p>
      )}

      {documents.isError && (
        <p role="alert">
          {documents.error instanceof ApiError
            ? documents.error.message
            : 'Unable to load documents.'}
        </p>
      )}

      {documents.isSuccess && (
        <>
          {!documents.data.items.length && (
            <p className="rounded-xl border border-line p-6 text-muted">
              No documents on this page.
            </p>
          )}

          <ul className="space-y-2">
            {documents.data.items.map(document => (
              <li
                key={document.id}
                className="flex items-center gap-3 rounded-xl border border-line p-3"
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
                  </p>
                </div>

                <span className="capitalize text-sm">
                  {document.status}
                </span>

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
                    onClick={() => {
                      if (
                        window.confirm(
                          `Permanently delete "${document.original_filename}"? This cannot be undone.`
                        )
                      ) {
                        remove.mutate(document.id)
                      }
                    }}
                  >
                    <Trash2 size={17}/>
                  </button>
                )}
              </li>
            ))}
          </ul>

          <div className="flex gap-2">
            {offset > 0 && (
              <button
                className={outline}
                onClick={() => setOffset(offset - 20)}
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
    </section>
  )
}
