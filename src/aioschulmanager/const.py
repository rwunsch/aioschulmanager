"""Endpoints of the Schulmanager Online API."""

from __future__ import annotations

from typing import Final

API_BASE_URL: Final = "https://login.schulmanager-online.de"
LOGIN_URL: Final = f"{API_BASE_URL}/api/login"
DEVICE_LOGIN_URL: Final = f"{API_BASE_URL}/api/login-with-user-device"
DELETE_DEVICE_URL: Final = f"{API_BASE_URL}/api/delete-user-device"
CALLS_URL: Final = f"{API_BASE_URL}/api/calls"
