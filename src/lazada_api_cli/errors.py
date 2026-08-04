"""Stable exceptions exposed by the Lazada client."""


class LazadaError(Exception):
    """Base class for errors callers may handle."""


class ConfigurationError(LazadaError):
    """Configuration or caller input is invalid."""


class CredentialError(LazadaError):
    """A required secret is unavailable or malformed."""


class AuthorizationError(LazadaError):
    """Seller authorization is missing, expired, or rejected."""


class SignatureError(LazadaError):
    """Lazada rejected the request signature."""


class RateLimitError(LazadaError):
    """Lazada throttled the request."""


class NetworkError(LazadaError):
    """The request failed before a trusted response was received."""


class ResponseValidationError(LazadaError):
    """Lazada returned a response with an unexpected shape."""


class APIError(LazadaError):
    """Lazada returned a business error."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.request_id = request_id
