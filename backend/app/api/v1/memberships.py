from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response

from app.db.dependencies import DatabaseSession
from app.schemas.membership import (
    MembershipListResponse,
    MembershipResponse,
    MembershipUpsert,
)
from app.security.current_user import CurrentUser
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import authorize_workspace
from app.services.memberships import (
    MembershipNotFound,
    OwnerMembershipProtected,
    TargetUserNotFound,
    list_memberships,
    remove_membership,
    upsert_membership,
)

router = APIRouter(prefix="/{workspace_id}/members")


@router.get("", response_model=MembershipListResponse)
def get_members(
    workspace_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
) -> MembershipListResponse:
    authorize_workspace(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.VIEW_MEMBERS,
    )

    memberships = list_memberships(
        session,
        workspace_id,
        limit + 1,
        offset,
    )

    response.headers["Cache-Control"] = "no-store"

    return MembershipListResponse(
        items=[
            MembershipResponse.model_validate(membership)
            for membership in memberships[:limit]
        ],
        limit=limit,
        offset=offset,
        has_more=len(memberships) > limit,
    )


@router.put(
    "/{member_id}",
    response_model=MembershipResponse,
)
def put_member(
    workspace_id: UUID,
    member_id: UUID,
    payload: MembershipUpsert,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> MembershipResponse:
    authorize_workspace(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.MANAGE_MEMBERS,
        lock_for_write=True,
    )

    try:
        membership = upsert_membership(
            session,
            workspace_id,
            member_id,
            payload.role,
        )
    except TargetUserNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail="Target user not found.",
        ) from exc
    except OwnerMembershipProtected as exc:
        raise HTTPException(
            status_code=409,
            detail="Workspace owner cannot be modified.",
        ) from exc

    result = MembershipResponse.model_validate(membership)

    session.commit()

    response.headers["Cache-Control"] = "no-store"

    return result


@router.delete("/{member_id}", status_code=204)
def delete_member(
    workspace_id: UUID,
    member_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
) -> Response:
    authorize_workspace(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.MANAGE_MEMBERS,
        lock_for_write=True,
    )

    try:
        remove_membership(
            session,
            workspace_id,
            member_id,
        )
    except MembershipNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail="Membership not found.",
        ) from exc
    except OwnerMembershipProtected as exc:
        raise HTTPException(
            status_code=409,
            detail="Workspace owner cannot be removed.",
        ) from exc

    session.commit()

    return Response(
        status_code=204,
        headers={"Cache-Control": "no-store"},
    )
