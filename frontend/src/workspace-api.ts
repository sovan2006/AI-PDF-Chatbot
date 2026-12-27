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
