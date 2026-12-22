from typing import Annotated

from fastapi import Depends, HTTPException

from app.db.dependencies import DatabaseSession
from app.db.models import User
from app.security.dependencies import CurrentIdentity
from app.services.users import find_user


def get_current_user(
    identity: CurrentIdentity,
    session: DatabaseSession,
) -> User:
    user = find_user(session, identity)

    if user is None:
        raise HTTPException(
            status_code=404,
            detail="User profile has not been provisioned.",
        )

    return user


CurrentUser = Annotated[
    User,
    Depends(get_current_user),
]
