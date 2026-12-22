from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.jwt import ACCESS_SCOPE, AuthenticatedIdentity

bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    bearerFormat="JWT",
)


def require_identity(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> AuthenticatedIdentity:
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    verifier = request.app.state.auth_verifier

    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable.",
        )

    try:
        return verifier.verify(credentials.credentials)

    except InvalidAccessToken:
        raise HTTPException(
            status_code=401,
            detail="Invalid access token.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from None

    except InsufficientScope:
        raise HTTPException(
            status_code=403,
            detail="Insufficient access scope.",
            headers={
                "WWW-Authenticate": (
                    f'Bearer error="insufficient_scope", scope="{ACCESS_SCOPE}"'
                )
            },
        ) from None

    except IdentityProviderUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable.",
        ) from None


CurrentIdentity = Annotated[
    AuthenticatedIdentity,
    Depends(require_identity),
]
