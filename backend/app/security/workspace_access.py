from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Workspace
from app.schemas.workspace import WorkspaceRole
from app.security.permissions import WorkspacePermission, has_permission
from app.services.workspaces import get_workspace_for_user


@dataclass(frozen=True, slots=True)
class WorkspaceAccess:
    workspace: Workspace
    role: WorkspaceRole


def check_workspace_access(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    permission: WorkspacePermission,
) -> WorkspaceAccess:
    result = get_workspace_for_user(
        session=session,
        user_id=user_id,
        workspace_id=workspace_id,
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Workspace not found.",
        )

    workspace, role = result

    if not has_permission(role, permission):
        raise HTTPException(
            status_code=403,
            detail="Insufficient workspace permissions.",
        )

    return WorkspaceAccess(
        workspace=workspace,
        role=WorkspaceRole(role),
    )


def authorize_workspace(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    permission: WorkspacePermission,
    *,
    lock_for_write: bool = False,
) -> WorkspaceAccess:
    access = check_workspace_access(session, user_id, workspace_id, permission)

    if not lock_for_write:
        return access

    statement = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    locked_workspace = session.scalars(statement).one_or_none()

    if locked_workspace is None:
        raise HTTPException(
            status_code=404,
            detail="Workspace not found.",
        )

    return check_workspace_access(session, user_id, workspace_id, permission)
