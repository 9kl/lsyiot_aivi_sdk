"""Transport failures and API errors are distinct from device business outcomes."""


class AiviError(Exception):
    """Base SDK exception."""


class APIError(AiviError):
    """HTTP/API error; request_id can be used to find platform call history."""

    def __init__(
        self, message: str, *, status_code: int, code: int | None = None, request_id: str | None = None
    ):
        self.status_code = status_code
        self.code = code
        self.request_id = request_id
        super().__init__(message)


class TransportError(AiviError):
    """Network failure; the server may already have executed the request."""


class RequestTimeout(TransportError):
    """An HTTP request timed out. A control command must not be blindly retried."""


class ProtocolError(AiviError):
    """The server did not return the expected JSON envelope or JPEG."""


class WaitTimeout(AiviError):
    """Polling did not reach the expected state within the requested wait window."""


class LeaseRenewalError(AiviError):
    """Managed lease renewal failed; inspect .cause for the original SDK error."""

    def __init__(self, cause: Exception):
        self.cause = cause
        super().__init__("自动续租失败，请检查租约状态或重新申请")
