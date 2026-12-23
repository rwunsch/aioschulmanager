"""Asynchronous Python client for the Schulmanager Online API."""

from __future__ import annotations

from .bundle import BundleDetectionError, BundleVersionCache, detect_bundle_version
from .client import (
    SchulmanagerAPI,
    failure_api_status,
    failure_reason,
    is_temporary_connection_error,
)
from .exceptions import (
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
)

__version__ = "0.2.0"

__all__ = [
    "BundleDetectionError",
    "BundleVersionCache",
    "SchulmanagerAPI",
    "SchulmanagerAPIError",
    "SchulmanagerAuthError",
    "SchulmanagerTwoFactorError",
    "__version__",
    "detect_bundle_version",
    "failure_api_status",
    "failure_reason",
    "is_temporary_connection_error",
]
