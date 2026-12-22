from fastapi import APIRouter, Response

from app.db.dependencies import DatabaseSession
from app.schemas.auth import AuthSessionResponse
from app.schemas.user import UserResponse
from app.security.current_user import CurrentUser
from app.security.dependencies import CurrentIdentity
from app.services.users import provision_user

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


@router.get(
    "/session",
    response_model=AuthSessionResponse,
)
def read_session(
    identity: CurrentIdentity,
    response: Response,
) -> AuthSessionResponse:
    response.headers["Cache-Control"] = "no-store"

    return AuthSessionResponse(
        issuer=identity.issuer,
        subject=identity.subject,
    )


@router.post(
    "/bootstrap",
    response_model=UserResponse,
)
def bootstrap_user(
    identity: CurrentIdentity,
    session: DatabaseSession,
    response: Response,
) -> UserResponse:
    response.headers["Cache-Control"] = "no-store"

    with session.begin():
        user = provision_user(session, identity)
        result = UserResponse.model_validate(user)

    return result


@router.get(
    "/me",
    response_model=UserResponse,
)
def read_current_user(
    user: CurrentUser,
    response: Response,
) -> UserResponse:
    response.headers["Cache-Control"] = "no-store"

    return UserResponse.model_validate(user)
