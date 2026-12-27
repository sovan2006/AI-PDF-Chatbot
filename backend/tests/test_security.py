import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError
from pydantic import ValidationError

from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.jwt import JWTVerifier
from app.security.settings import AuthSettings


@pytest.fixture(scope="module")
def private_key():
    return rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )


@pytest.fixture
def settings():
    return AuthSettings(
        auth_issuer="https://identity.example/",
        auth_audience="https://api.documind.example",
        auth_jwks_url="https://identity.example/jwks.json",
        auth_client_id="test-client",
        _env_file=None,
    )


@pytest.fixture
def verifier(private_key, settings):
    client = MagicMock(spec=PyJWKClient)

    client.get_signing_key_from_jwt.return_value = SimpleNamespace(
        key=private_key.public_key(),
        algorithm_name="RS256",
    )

    return JWTVerifier(
        settings,
        jwks_client=client,
    )


def make_token(private_key, overrides=None, token_type="at+jwt"):
    now = int(time.time())

    claims = {
        "iss": "https://identity.example/",
        "aud": "https://api.documind.example",
        "sub": "user-123",
        "client_id": "test-client",
        "scope": "documind:access",
        "jti": "test-token",
        "iat": now,
        "exp": now + 300,
    }

    claims.update(overrides or {})

    return jwt.encode(
        claims,
        private_key,
        algorithm="RS256",
        headers={
            "kid": "test-key",
            "typ": token_type,
        },
    )


def test_valid_access_token(private_key, verifier):
    identity = verifier.verify(make_token(private_key))

    assert identity.subject == "user-123"
    assert identity.issuer == "https://identity.example/"


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "https://wrong-api.example"},
        {"iss": "https://wrong-issuer.example/"},
        {"exp": 1},
        {"exp": None},
        {"sub": ""},
        {"sub": "x" * 256},
        {"iat": 4102444800},
        {"client_id": ""},
        {"jti": ""},
    ],
)
def test_invalid_claims(private_key, verifier, overrides):
    token = make_token(private_key, overrides)

    with pytest.raises(InvalidAccessToken):
        verifier.verify(token)


def test_id_token_rejected(private_key, verifier):
    token = make_token(
        private_key,
        token_type="JWT",
    )

    with pytest.raises(InvalidAccessToken):
        verifier.verify(token)


def test_wrong_algorithm_rejected(verifier):
    token = jwt.encode(
        {"sub": "user-123"},
        "x" * 32,
        algorithm="HS256",
        headers={
            "kid": "test-key",
            "typ": "at+jwt",
        },
    )

    with pytest.raises(InvalidAccessToken):
        verifier.verify(token)


def test_wrong_signature_rejected(verifier):
    other_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    with pytest.raises(InvalidAccessToken):
        verifier.verify(make_token(other_key))


def test_malformed_token_rejected(verifier):
    with pytest.raises(InvalidAccessToken):
        verifier.verify("not-a-jwt")


def test_empty_token_rejected(verifier):
    with pytest.raises(InvalidAccessToken):
        verifier.verify("")


def test_identity_provider_unavailable(private_key, verifier):
    verifier.jwks_client.get_signing_key_from_jwt.side_effect = (
        PyJWKClientConnectionError("Connection failed")
    )

    with pytest.raises(IdentityProviderUnavailable):
        verifier.verify(make_token(private_key))


def test_insecure_issuer_rejected():
    with pytest.raises(ValidationError):
        AuthSettings(
            auth_issuer="http://identity.example/",
            auth_audience="documind",
            auth_jwks_url="https://identity.example/jwks.json",
            auth_client_id="test-client",
            _env_file=None,
        )


def test_wrong_client_rejected(private_key, verifier):
    token = make_token(
        private_key,
        {"client_id": "unapproved-client"},
    )

    with pytest.raises(InvalidAccessToken):
        verifier.verify(token)


def test_missing_permission_rejected(private_key, verifier):
    token = make_token(
        private_key,
        {"scope": "read:other-api"},
    )

    with pytest.raises(InsufficientScope):
        verifier.verify(token)


def test_wrong_signing_key_algorithm(private_key, verifier):
    key = verifier.jwks_client.get_signing_key_from_jwt.return_value
    key.algorithm_name = "RS384"

    with pytest.raises(InvalidAccessToken):
        verifier.verify(make_token(private_key))


def test_jwks_malformed_payload_maps_to_unavailable(private_key, verifier):
    from jwt.exceptions import PyJWKClientError

    verifier.jwks_client.get_signing_key_from_jwt.side_effect = PyJWKClientError(
        "The JWK Set response is not a JSON object."
    )

    with pytest.raises(IdentityProviderUnavailable):
        verifier.verify(make_token(private_key))


def test_jwks_set_error_maps_to_unavailable(private_key, verifier):
    from jwt.exceptions import PyJWKSetError

    verifier.jwks_client.get_signing_key_from_jwt.side_effect = PyJWKSetError(
        "No usable keys."
    )

    with pytest.raises(IdentityProviderUnavailable):
        verifier.verify(make_token(private_key))


def test_unknown_kid_maps_to_invalid_token(private_key, verifier):
    from jwt.exceptions import PyJWKClientError

    verifier.jwks_client.get_signing_key_from_jwt.side_effect = PyJWKClientError(
        'Unable to find a signing key that matches: "unknown-kid"'
    )

    with pytest.raises(InvalidAccessToken):
        verifier.verify(make_token(private_key))
