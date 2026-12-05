"""AIVI public API SDK. Set AIVI_BASE_URL and AIVI_API_KEY or pass them explicitly."""

from ._version import __version__
from .client import AiviClient
from .exceptions import (
    AiviError,
    APIError,
    LeaseRenewalError,
    ProtocolError,
    RequestTimeout,
    TransportError,
    WaitTimeout,
)
from .lease import ManagedLease

__all__ = [
    "AiviClient",
    "ManagedLease",
    "AiviError",
    "APIError",
    "TransportError",
    "RequestTimeout",
    "ProtocolError",
    "WaitTimeout",
    "LeaseRenewalError",
    "__version__",
]
