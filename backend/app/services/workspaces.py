from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Workspace, WorkspaceMember


def create_workspace(
    session: Session,
    user_id: UUID,
    name: str,
) -> Workspace:
    workspace = Workspace(name=name)

    session.add(workspace)
    session.flush()

    membership = WorkspaceMember(
        workspace_id=workspace.id,
        user_id=user_id,
        role="owner",
    )

    session.add(membership)
    session.flush()

    return workspace


def accessible_workspaces_statement(user_id: UUID):
    return (
        select(Workspace, WorkspaceMember.role)
        .join(
            WorkspaceMember,
            WorkspaceMember.workspace_id == Workspace.id,
        )
        .where(WorkspaceMember.user_id == user_id)
    )


def list_workspaces(
    session: Session,
    user_id: UUID,
    limit: int,
    offset: int,
) -> list[tuple[Workspace, str]]:
    statement = (
        accessible_workspaces_statement(user_id)
        .order_by(
            Workspace.created_at.desc(),
            Workspace.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )

    return [(workspace, role) for workspace, role in session.execute(statement)]


def get_workspace_for_user(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
) -> tuple[Workspace, str] | None:
    statement = accessible_workspaces_statement(user_id).where(
        Workspace.id == workspace_id
    )

    row = session.execute(statement).one_or_none()

    if row is None:
        return None

    workspace, role = row

    return workspace, role
