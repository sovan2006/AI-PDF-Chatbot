import { useQuery } from '@tanstack/react-query'
import { CheckCircle, Clock, AlertCircle } from 'lucide-react'
import { ApiError, type createApi } from './api'
import { outline } from './ui'
import {
  readProcessing,
  embeddingPercent,
  processingLabels,
  shouldPollProcessing,
} from './processing-api'

type Props = {
  subject: string
  workspaceId: string
  documentId: string
  request: ReturnType<typeof createApi>
}

export function DocumentProcessing({
  subject,
  workspaceId,
  documentId,
  request,
}: Props) {
  const query = useQuery({
    queryKey: [
      'document-processing',
      subject,
      workspaceId,
      documentId,
    ],
    queryFn: ({ signal }) => readProcessing(
      request,
      workspaceId,
      documentId,
      signal,
    ),
    retry: false,
    refetchInterval: state => {
      const data = state.state.data

      if (state.state.error || !data) return false

      return shouldPollProcessing(data.status)
        ? 5000
        : false
    },
    refetchIntervalInBackground: false,
  })

  if (query.isPending) {
    return (
      <p
        role="status"
        className="basis-full text-sm text-muted"
      >
        Checking processing status…
      </p>
    )
  }

  if (query.isError) {
    return (
      <div className="basis-full space-y-2">
        <p role="alert" className="text-sm text-muted">
          {query.error instanceof ApiError
            ? query.error.message
            : 'Processing status unavailable.'}
        </p>

        <button
          className={outline}
          onClick={() => void query.refetch()}
        >
          Retry status
        </button>
      </div>
    )
  }

  const record = query.data
  const progress = embeddingPercent(record)
  const complete = record.status === 'indexed'

  const failed = (
    record.status.endsWith('_failed') ||
    record.status === 'no_text'
  )

  return (
    <div className="basis-full space-y-2 border-t border-line pt-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {complete
          ? <CheckCircle size={17} className="text-emerald-700 dark:text-emerald-400"/>
          : failed
            ? <AlertCircle size={17} className="text-accent"/>
            : <Clock size={17} className="text-muted"/>
        }

        <span className={complete ? 'font-semibold text-emerald-700 dark:text-emerald-400' : 'font-semibold'}>
          {processingLabels[record.status]}
        </span>
      </div>

      <p className="text-sm text-muted">
        {record.page_count} pages
        {' · '}
        {record.chunk_count} chunks
        {' · '}
        {record.embedded_chunks} embedded
      </p>

      {progress !== null && (
        <>
          <div className="flex flex-wrap justify-between gap-2 text-xs text-muted">
            <span>
              {record.embedded_chunks} of {record.chunk_count} chunks
            </span>
            <span>{progress}% embedded</span>
          </div>

          <progress
            aria-label="Embedding progress"
            className={`h-2 w-full ${
              complete
                ? 'accent-emerald-700 dark:accent-emerald-400'
                : 'accent-[#a44024]'
            }`}
            value={record.embedded_chunks}
            max={record.chunk_count}
          />
        </>
      )}

      {record.failed_embeddings > 0 && (
        <p role="alert" className="text-sm text-accent">
          Failed embedding jobs: {record.failed_embeddings}
        </p>
      )}

      {complete && (
        <p className="text-xs text-muted">
          Document indexing complete.
        </p>
      )}
    </div>
  )
}
