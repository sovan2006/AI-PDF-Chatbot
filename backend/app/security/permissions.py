from enum import StrEnum

from app.schemas.workspace import WorkspaceRole


class WorkspacePermission(StrEnum):
    VIEW_WORKSPACE = "workspace:view"
    RENAME_WORKSPACE = "workspace:rename"
    DELETE_WORKSPACE = "workspace:delete"
    VIEW_MEMBERS = "members:view"
    MANAGE_MEMBERS = "members:manage"
    READ_DOCUMENTS = "documents:read"
    UPLOAD_DOCUMENTS = "documents:upload"
    DELETE_DOCUMENTS = "documents:delete"


ROLE_PERMISSIONS = {
    WorkspaceRole.OWNER: frozenset(
        {
            WorkspacePermission.VIEW_WORKSPACE,
            WorkspacePermission.RENAME_WORKSPACE,
            WorkspacePermission.DELETE_WORKSPACE,
            WorkspacePermission.VIEW_MEMBERS,
            WorkspacePermission.MANAGE_MEMBERS,
            WorkspacePermission.READ_DOCUMENTS,
            WorkspacePermission.UPLOAD_DOCUMENTS,
            WorkspacePermission.DELETE_DOCUMENTS,
        }
    ),
    WorkspaceRole.ADMIN: frozenset(
        {
            WorkspacePermission.VIEW_WORKSPACE,
            WorkspacePermission.RENAME_WORKSPACE,
            WorkspacePermission.VIEW_MEMBERS,
            WorkspacePermission.READ_DOCUMENTS,
            WorkspacePermission.UPLOAD_DOCUMENTS,
            WorkspacePermission.DELETE_DOCUMENTS,
        }
    ),
    WorkspaceRole.MEMBER: frozenset(
        {
            WorkspacePermission.VIEW_WORKSPACE,
            WorkspacePermission.READ_DOCUMENTS,
            WorkspacePermission.UPLOAD_DOCUMENTS,
        }
    ),
    WorkspaceRole.VIEWER: frozenset(
        {
            WorkspacePermission.VIEW_WORKSPACE,
            WorkspacePermission.READ_DOCUMENTS,
        }
    ),
}


def has_permission(
    role: str,
    permission: WorkspacePermission,
) -> bool:
    try:
        workspace_role = WorkspaceRole(role)
    except ValueError:
        return False

    return permission in ROLE_PERMISSIONS.get(
        workspace_role,
        frozenset(),
    )
