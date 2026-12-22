"""Exceptions raised by the Schulmanager Online client."""

from __future__ import annotations

from typing import Any


def valid_api_status(value: Any) -> int | None:
    """Return a real integer HTTP-style status (100-599), else None.

    Booleans, floats, strings and out-of-range numbers are server content that
    is never taken over.
    """
    return value if type(value) is int and 100 <= value <= 599 else None


class SchulmanagerAPIError(Exception):
    """An API failure with a message constructed by the client.

    ``reason`` is a fixed failure category (for example ``cannot_connect``,
    ``access_denied``, ``invalid_response``), never server text. ``retryable``
    says whether trying again later can help.
    """

    def __init__(
        self,
        message: str,
        *,
        reason: str = "cannot_connect",
        retryable: bool = False,
        api_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.retryable = retryable
        # Numeric API status that caused the failure; None when absent or invalid.
        self.api_status = valid_api_status(api_status)


class SchulmanagerAuthError(SchulmanagerAPIError):
    """The login itself was rejected (HTTP 401/403 on /api/login).

    Only this confirmed credential rejection means the credentials need to be
    entered again. A 401/403 from a single API module is a permission problem,
    not this.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="invalid_auth", retryable=False)


class SchulmanagerTwoFactorError(SchulmanagerAuthError):
    """The password was accepted, but the account asks for a two-factor code.

    ``method`` is "email" or "totp". Every password login of an account with
    e-mail codes sends a new e-mail, so no further login is attempted on its own.
    """

    def __init__(self, method: str) -> None:
        super().__init__("Login needs a two-factor code")
        self.reason = "two_factor_required"
        self.method = method


def untrusted_network_error() -> SchulmanagerAPIError:
    """The school blocks logins from this network (HTTP 403 with ``untrustedNetwork``).

    Not a credential problem: no new credentials are needed; retry slowly like a
    connection error.
    """
    return SchulmanagerAPIError(
        "Login blocked: the school does not accept logins from this network",
        reason="untrusted_network",
        retryable=True,
        api_status=403,
    )
