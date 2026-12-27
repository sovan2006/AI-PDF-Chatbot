import { useState } from 'react'
import {
  useQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import { FolderOpen, Plus } from 'lucide-react'
import { ConnectedDocuments } from './ConnectedDocuments'
import { ApiError, type createApi } from './api'
import { field, outline, primary } from './ui'
import {
  loadProfile,
  listWorkspaces,
  createWorkspace,
  readWorkspace,
  workspaceName,
} from './workspace-api'

type Props = {
  subject: string
  request: ReturnType<typeof createApi>
}

function safeError(error: unknown) {
  return error instanceof ApiError
    ? error.message
    : 'Unable to complete the request. Please try again.'
}

export function ConnectedWorkspaces({
  subject,
  request,
}: Props) {
  const client = useQueryClient()
  const [name, setName] = useState('')
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string | null>(null)

  const profile = useQuery({
    queryKey: ['connected-profile', subject],
    queryFn: ({ signal }) => loadProfile(request, signal),
    refetchOnWindowFocus: false,
  })

  const page = useQuery({
    queryKey: ['connected-workspaces', subject, offset],
    queryFn: ({ signal }) => listWorkspaces(request, offset, signal),
    enabled: profile.isSuccess,
  })

  const detail = useQuery({
    queryKey: ['connected-workspace', subject, selected],
    queryFn: ({ signal }) => readWorkspace(request, selected!, signal),
    enabled: profile.isSuccess && selected !== null,
  })

  const create = useMutation({
    mutationFn: (value: string) => createWorkspace(request, value),
    retry: false,
    onSuccess: async (workspace) => {
      setName('')
      setOffset(0)
      setSelected(workspace.id)
      await client.invalidateQueries({
        queryKey: ['connected-workspaces', subject],
      })
    },
  })

  if (profile.isPending) {
    return <p role="status">Loading your profile…</p>
  }

  if (profile.isError) {
    return <div role="alert">
      <p>{safeError(profile.error)}</p>
      <button className={outline} onClick={() => void profile.refetch()}>
        Retry
      </button>
    </div>
  }

  if (page.isPending) {
    return <p role="status">Loading workspaces…</p>
  }

  if (page.isError) {
    return <div role="alert">
      <p>{safeError(page.error)}</p>
      <button className={outline} onClick={() => void page.refetch()}>
        Retry
      </button>
    </div>
  }

  return (
    <section className="mt-8 space-y-5">
      <h2 className="font-display text-2xl font-extrabold">
        Your workspaces
      </h2>

      <form
        className="flex flex-wrap gap-2"
        onSubmit={event => {
          event.preventDefault()
          if (!create.isPending && workspaceName.safeParse(name).success) {
            create.mutate(name)
          }
        }}
      >
        <input
          aria-label="Workspace name"
          placeholder="New workspace name"
          className={`${field} flex-1`}
          maxLength={150}
          value={name}
          disabled={create.isPending}
          onChange={event => setName(event.target.value)}
        />
        <button
          className={primary}
          disabled={create.isPending || !workspaceName.safeParse(name).success}
          type="submit"
        >
          <Plus size={17}/>
          {create.isPending ? 'Creating…' : 'Create workspace'}
        </button>
      </form>

      {create.isError && <p role="alert">
        {safeError(create.error)} Refresh the workspace list before retrying.
      </p>}

      {page.data.items.length === 0 && (
        <p className="text-muted">No workspaces yet. Create your first workspace.</p>
      )}

      <div className="grid gap-3 sm:grid-cols-2">
        {page.data.items.map(workspace => (
          <button
            key={workspace.id}
            type="button"
            aria-pressed={selected === workspace.id}
            className="rounded-xl border border-line bg-paper p-4 text-left hover:bg-rail"
            onClick={() => setSelected(workspace.id)}
          >
            <FolderOpen size={22} className="mb-3 text-accent"/>
            <p className="break-words font-semibold">{workspace.name}</p>
            <p className="mt-1 capitalize text-muted">{workspace.role}</p>
          </button>
        ))}
      </div>

      <div className="flex gap-2">
        {offset > 0 && <button className={outline}
          onClick={() => { setSelected(null); setOffset(offset - 20) }}>
          Previous
        </button>}
        {page.data.has_more && offset < 10000 &&
          <button className={outline}
            onClick={() => { setSelected(null); setOffset(offset + 20) }}>
            Next
          </button>}
      </div>

      {selected && (
        <div className="rounded-xl border border-line bg-paper p-5">
          {detail.isPending && <p role="status">Opening workspace…</p>}
          {detail.isError && <p role="alert">{safeError(detail.error)}</p>}
          {detail.isSuccess && <>
            <h3 className="text-xl font-bold">{detail.data.name}</h3>
            <p className="mt-2 capitalize text-muted">
              Your access: {detail.data.role}
            </p>
            <ConnectedDocuments
              key={detail.data.id}
              subject={subject}
              workspaceId={detail.data.id}
              role={detail.data.role}
              request={request}
            />
          </>}
        </div>
      )}
    </section>
  )
}
