from dataclasses import dataclass

import jwt
from jwt import PyJWKClient
from jwt.exceptions import (
    PyJWKClientConnectionError,
    PyJWKClientError,
    PyJWKSetError,
    PyJWTError,
)

from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.settings import AuthSettings

ACCESS_SCOPE = "documind:access"


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    issuer: str
    subject: str


class JWTVerifier:
    def __init__(
        self,
        settings: AuthSettings,
        *,
        jwks_client: PyJWKClient | None = None,
    ):
        self.settings = settings

        self.jwks_client = (
            jwks_client
            if jwks_client is not None
            else PyJWKClient(
                settings.auth_jwks_url,
                cache_jwk_set=True,
                cache_keys=False,
                lifespan=300,
                timeout=5,
            )
        )

    def verify(self, token: str) -> AuthenticatedIdentity:
        if not token or len(token) > 16_384:
            raise InvalidAccessToken("Invalid access token.")

        try:
            header = jwt.get_unverified_header(token)

            if header.get("alg") != "RS256":
                raise InvalidAccessToken("Invalid access token.")

            if header.get("typ") not in (
                "at+jwt",
                "application/at+jwt",
            ):
                raise InvalidAccessToken("Invalid access token.")

            kid = header.get("kid")

            if (
                not isinstance(kid, str)
                or not kid
                or len(kid) > 256
                or "crit" in header
            ):
                raise InvalidAccessToken("Invalid access token.")

            signing_key = self.jwks_client.get_signing_key_from_jwt(token)

            if signing_key.algorithm_name != "RS256":
                raise InvalidAccessToken("Invalid access token.")

            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.settings.auth_audience,
                issuer=self.settings.auth_issuer,
                leeway=self.settings.auth_clock_skew_seconds,
                options={
                    "require": [
                        "exp",
                        "iat",
                        "iss",
                        "aud",
                        "sub",
                        "client_id",
                        "jti",
                    ],
                },
            )

            subject = claims["sub"]

            if (
                not isinstance(subject, str)
                or not subject.strip()
                or len(subject) > 255
            ):
                raise InvalidAccessToken("Invalid access token.")

            for name in ("client_id", "jti"):
                value = claims[name]

                if not isinstance(value, str) or not value.strip():
                    raise InvalidAccessToken("Invalid access token.")

            if claims["client_id"] != self.settings.auth_client_id:
                raise InvalidAccessToken("Invalid access token.")

            scope = claims.get("scope", "")

            if not isinstance(scope, str) or ACCESS_SCOPE not in scope.split():
                raise InsufficientScope("Insufficient access scope.")

            return AuthenticatedIdentity(
                issuer=claims["iss"],
                subject=subject,
            )

        except (PyJWKClientConnectionError, PyJWKSetError):
            raise IdentityProviderUnavailable(
                "Identity provider unavailable."
            ) from None

        except PyJWKClientError as exc:
            if str(exc).startswith("Unable to find a signing key that matches:"):
                raise InvalidAccessToken("Invalid access token.") from None

            raise IdentityProviderUnavailable(
                "Identity provider unavailable."
            ) from None

        except PyJWTError:
            raise InvalidAccessToken("Invalid access token.") from None
