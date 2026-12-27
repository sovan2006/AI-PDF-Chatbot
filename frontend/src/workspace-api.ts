import { z } from 'zod'
import type { createApi } from './api'

type Request = ReturnType<typeof createApi>

export const profileSchema = z.object({
  id: z.string().uuid(),
  email: z.string().nullable(),
  display_name: z.string().nullable(),
  created_at: z.iso.datetime({ offset: true }),
})

export const workspaceSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1),
  created_at: z.iso.datetime({ offset: true }),
  role: z.enum(['owner', 'admin', 'member', 'viewer']),
})

export const workspaceListSchema = z.object({
  items: z.array(workspaceSchema),
  limit: z.number().int().min(1).max(100),
  offset: z.number().int().min(0).max(10000),
  has_more: z.boolean(),
})

export const workspaceName = z.string().trim()
  .min(1).max(150)
  .refine(value => !/[\u0000-\u001f\u007f]/.test(value))

export const assignableRole = z.enum(['admin', 'member', 'viewer'])

export const membershipSchema = z.object({
  workspace_id: z.string().uuid(),
  user_id: z.string().uuid(),
  role: z.enum(['owner', 'admin', 'member', 'viewer']),
  created_at: z.iso.datetime({ offset: true }),
})

export const membershipListSchema = z.object({
  items: z.array(membershipSchema),
  limit: z.number().int().min(1).max(100),
  offset: z.number().int().min(0).max(10000),
  has_more: z.boolean(),
})

export type WorkspaceRecord = z.infer<typeof workspaceSchema>
export type WorkspaceRole = WorkspaceRecord['role']
export type MembershipRecord = z.infer<typeof membershipSchema>
export type AssignableRole = z.infer<typeof assignableRole>
export type ProfileRecord = z.infer<typeof profileSchema>

export async function loadProfile(
  request: Request,
  signal?: AbortSignal,
) {
  const provisioned = await request(
    '/auth/bootstrap', profileSchema, { method: 'POST', signal },
  )
  const profile = await request(
    '/auth/me', profileSchema, { signal },
  )

  if (provisioned.data.id !== profile.data.id) {
    throw new Error('Profile identity mismatch')
  }

  return profile.data
}

export async function listWorkspaces(
  request: Request,
  offset = 0,
  signal?: AbortSignal,
) {
  const result = await request(
    `/workspaces?limit=20&offset=${offset}`,
    workspaceListSchema,
    { signal },
  )
  return result.data
}

export async function createWorkspace(
  request: Request,
  name: string,
) {
  const result = await request(
    '/workspaces', workspaceSchema,
    {
      method: 'POST',
      body: { name: workspaceName.parse(name) },
    },
  )
  return result.data
}

export async function readWorkspace(
  request: Request,
  id: string,
  signal?: AbortSignal,
) {
  const result = await request(
    `/workspaces/${encodeURIComponent(z.string().uuid().parse(id))}`,
    workspaceSchema,
    { signal },
  )
  return result.data
}

export async function renameWorkspace(
  request: Request,
  id: string,
  name: string,
) {
  const result = await request(
    `/workspaces/${encodeURIComponent(z.string().uuid().parse(id))}`,
    workspaceSchema,
    {
      method: 'PATCH',
      body: { name: workspaceName.parse(name) },
    },
  )
  return result.data
}

export async function listMembers(
  request: Request,
  workspaceId: string,
  offset = 0,
  signal?: AbortSignal,
) {
  const id = z.string().uuid().parse(workspaceId)
  const result = await request(
    `/workspaces/${encodeURIComponent(id)}/members?limit=20&offset=${offset}`,
    membershipListSchema,
    { signal },
  )
  if (result.data.items.some(item => item.workspace_id !== id)) {
    throw new Error('MEMBERSHIP_SCOPE_MISMATCH')
  }
  return result.data
}

export async function upsertMember(
  request: Request,
  workspaceId: string,
  memberId: string,
  role: AssignableRole,
) {
  const wsId = z.string().uuid().parse(workspaceId)
  const userId = z.string().uuid().parse(memberId)
  const result = await request(
    `/workspaces/${encodeURIComponent(wsId)}/members/${encodeURIComponent(userId)}`,
    membershipSchema,
    {
      method: 'PUT',
      body: { role: assignableRole.parse(role) },
    },
  )
  if (result.data.workspace_id !== wsId || result.data.user_id !== userId) {
    throw new Error('MEMBERSHIP_SCOPE_MISMATCH')
  }
  return result.data
}

export async function removeMember(
  request: Request,
  workspaceId: string,
  memberId: string,
) {
  const wsId = z.string().uuid().parse(workspaceId)
  const userId = z.string().uuid().parse(memberId)
  const response = await request(
    `/workspaces/${encodeURIComponent(wsId)}/members/${encodeURIComponent(userId)}`,
    z.undefined(),
    { method: 'DELETE' },
  )
  if (response.status !== 204) {
    throw new Error('INVALID_MEMBER_DELETE_RESPONSE')
  }
}
