import { describe, expect, it } from 'vitest'
import {
  workspaceSchema,
  workspaceListSchema,
  workspaceName,
} from './workspace-api'

const workspace = {
  id: '12345678-1234-4234-8234-123456789abc',
  name: 'Research workspace',
  created_at: '2026-12-27T09:00:00Z',
  role: 'owner',
}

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
})
