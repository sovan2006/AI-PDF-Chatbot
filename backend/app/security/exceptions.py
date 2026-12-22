class InvalidAccessToken(Exception):
    """The supplied access token is invalid."""


class IdentityProviderUnavailable(Exception):
    """The identity provider could not be reached."""


class InsufficientScope(Exception):
    """The access token lacks the required permission."""
