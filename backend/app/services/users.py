from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import User
from app.security.jwt import AuthenticatedIdentity


def find_user(
    session: Session,
    identity: AuthenticatedIdentity,
) -> User | None:
    statement = select(User).where(
        User.auth_issuer == identity.issuer,
        User.auth_subject == identity.subject,
    )

    return session.scalars(statement).one_or_none()


def provision_user(
    session: Session,
    identity: AuthenticatedIdentity,
) -> User:
    existing_user = find_user(session, identity)

    if existing_user is not None:
        return existing_user

    statement = (
        insert(User)
        .values(
            auth_issuer=identity.issuer,
            auth_subject=identity.subject,
        )
        .on_conflict_do_nothing(
            constraint="uq_users_auth_identity",
        )
        .returning(User)
    )

    user = session.scalars(statement).one_or_none()

    if user is None:
        user = find_user(session, identity)

    if user is None:
        raise RuntimeError("User provisioning failed.")

    return user
