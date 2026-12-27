import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from './api'
import {
  workspaceSchema,
  workspaceListSchema,
  workspaceName,
  renameWorkspace,
  listMembers,
  upsertMember,
  removeMember,
} from './workspace-api'

const workspace = {
  id: '12345678-1234-4234-8234-123456789abc',
  name: 'Research workspace',
  created_at: '2026-12-27T09:00:00Z',
  role: 'owner',
}

const memberId = '87654321-4321-4321-8321-cba987654321'

afterEach(() => vi.unstubAllGlobals())

describe('workspace API contracts', () => {
  it('accepts a valid workspace', () => {
    expect(workspaceSchema.parse(workspace)).toEqual(workspace)
  })

  it('rejects an unknown role', () => {
    expect(workspaceSchema.safeParse({
      ...workspace, role: 'superadmin',
    }).success).toBe(false)
  })

  it('validates workspace names', () => {
    expect(workspaceName.parse(' Research ')).toBe('Research')
    expect(workspaceName.safeParse(' ').success).toBe(false)
    expect(workspaceName.safeParse('x'.repeat(151)).success).toBe(false)
  })

  it('accepts an empty workspace list', () => {
    expect(workspaceListSchema.safeParse({
      items: [], limit: 20, offset: 0, has_more: false,
    }).success).toBe(true)
  })

  it('rejects malformed workspace data', () => {
    expect(workspaceSchema.safeParse({
      ...workspace, id: 'invalid',
    }).success).toBe(false)
  })

  it('renames a workspace via PATCH', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ ...workspace, name: 'Renamed' }), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await renameWorkspace(createApi(async () => 'tok'), workspace.id, ' Renamed ')
    expect(result.name).toBe('Renamed')
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/workspaces/${workspace.id}`),
      expect.objectContaining({ method: 'PATCH' }),
    )
  })

  it('lists, upserts, and removes workspace members safely', async () => {
    const member = {
      workspace_id: workspace.id,
      user_id: memberId,
      role: 'viewer',
      created_at: '2026-12-27T09:00:00Z',
    }
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [member], limit: 20, offset: 0, has_more: false }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ...member, role: 'member' }), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 })),
    )

    const api = createApi(async () => 'tok')
    expect((await listMembers(api, workspace.id)).items).toHaveLength(1)
    expect((await upsertMember(api, workspace.id, memberId, 'member')).role).toBe('member')
    await expect(removeMember(api, workspace.id, memberId)).resolves.toBeUndefined()
  })

  it('rejects foreign workspace members', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      new Response(JSON.stringify({
        items: [{
          workspace_id: memberId,
          user_id: memberId,
          role: 'viewer',
          created_at: '2026-12-27T09:00:00Z',
        }],
        limit: 20,
        offset: 0,
        has_more: false,
      })),
    ))

    await expect(listMembers(createApi(async () => 'tok'), workspace.id)).rejects.toThrow(
      'MEMBERSHIP_SCOPE_MISMATCH',
    )
  })
})
