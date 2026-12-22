from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.user import User
from app.db.models.workspace_member import WorkspaceMember


class TargetUserNotFound(Exception):
    pass


class MembershipNotFound(Exception):
    pass


class OwnerMembershipProtected(Exception):
    pass


def list_memberships(
    session: Session,
    workspace_id: UUID,
    limit: int,
    offset: int,
) -> list[WorkspaceMember]:
    statement = (
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(
            WorkspaceMember.created_at,
            WorkspaceMember.user_id,
        )
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement).all())


def get_membership(
    session: Session,
    workspace_id: UUID,
    member_id: UUID,
) -> WorkspaceMember | None:
    return session.get(
        WorkspaceMember,
        (workspace_id, member_id),
    )


def upsert_membership(
    session: Session,
    workspace_id: UUID,
    member_id: UUID,
    role: str,
) -> WorkspaceMember:
    if role not in {"admin", "member", "viewer"}:
        raise ValueError("Invalid assignable role")

    membership = get_membership(session, workspace_id, member_id)

    if membership is not None and membership.role == "owner":
        raise OwnerMembershipProtected

    if membership is None:
        if session.get(User, member_id) is None:
            raise TargetUserNotFound

        membership = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=member_id,
            role=role,
        )
        session.add(membership)
    else:
        membership.role = role

    session.flush()

    return membership


def remove_membership(
    session: Session,
    workspace_id: UUID,
    member_id: UUID,
) -> None:
    membership = get_membership(session, workspace_id, member_id)

    if membership is None:
        raise MembershipNotFound

    if membership.role == "owner":
        raise OwnerMembershipProtected

    session.delete(membership)
    session.flush()
