from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from app.api.v1.memberships import router as membership_router
from app.db.dependencies import DatabaseSession
from app.db.models import Workspace
from app.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceListResponse,
    WorkspaceRename,
    WorkspaceResponse,
    WorkspaceRole,
)
from app.security.current_user import CurrentUser
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import authorize_workspace
from app.services import workspaces

router = APIRouter(
    prefix="/workspaces",
    tags=["Workspaces"],
)


def workspace_response(
    workspace: Workspace,
    role: str,
) -> WorkspaceResponse:
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        created_at=workspace.created_at,
        role=WorkspaceRole(role),
    )


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=201,
)
def create_workspace(
    payload: WorkspaceCreate,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> WorkspaceResponse:
    response.headers["Cache-Control"] = "no-store"

    workspace = workspaces.create_workspace(
        session=session,
        user_id=user.id,
        name=payload.name,
    )

    result = workspace_response(workspace, "owner")

    session.commit()

    return result


@router.get(
    "",
    response_model=WorkspaceListResponse,
)
def list_workspaces(
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> WorkspaceListResponse:
    response.headers["Cache-Control"] = "no-store"

    rows = workspaces.list_workspaces(
        session=session,
        user_id=user.id,
        limit=limit + 1,
        offset=offset,
    )

    return WorkspaceListResponse(
        items=[workspace_response(workspace, role) for workspace, role in rows[:limit]],
        limit=limit,
        offset=offset,
        has_more=len(rows) > limit,
    )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
)
def read_workspace(
    workspace_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> WorkspaceResponse:
    response.headers["Cache-Control"] = "no-store"

    access = authorize_workspace(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.VIEW_WORKSPACE,
    )

    return workspace_response(
        access.workspace,
        access.role,
    )


@router.patch(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
)
def rename_workspace(
    workspace_id: UUID,
    payload: WorkspaceRename,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> WorkspaceResponse:
    response.headers["Cache-Control"] = "no-store"

    access = authorize_workspace(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.RENAME_WORKSPACE,
        lock_for_write=True,
    )

    access.workspace.name = payload.name

    session.flush()

    result = workspace_response(
        access.workspace,
        access.role,
    )

    session.commit()

    return result


router.include_router(membership_router)
