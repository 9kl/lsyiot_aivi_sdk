"""Optional consumer-side renewal. Platform reconciliation still owns stream state."""

from __future__ import annotations

import copy
import threading
import time
from typing import TYPE_CHECKING, Any

from .exceptions import AiviError, LeaseRenewalError, ProtocolError, WaitTimeout
from .resources import _identity, _interval, _positive

if TYPE_CHECKING:
    from .resources import Streams


class ManagedLease:
    """Use only inside a with block; check() surfaces background renewal failures.

    Renewal sends an empty payload. It does not report running, decoded frames or
    acknowledge generations. Inspect refreshed output generations and reconnect
    your own decoder/worker when they change.
    """

    def __init__(self, streams: Streams, options: dict[str, Any]):
        self._streams = streams
        self._options = options
        self._claim: dict[str, Any] | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self._entered = False
        self._closed = False
        self.cleanup_error: Exception | None = None

    def __enter__(self) -> ManagedLease:
        if self._entered or self._closed:
            raise RuntimeError("租约上下文不能重复使用")
        self._entered = True
        self._claim = self._streams.acquire(**self._options)
        self.lease_id = _identity(self._claim["lease"]["lease_id"])
        client = self._streams._client
        with client._lock:
            client._leases.add(self)
        try:
            self._renew_interval(self._claim)
            self._thread = threading.Thread(target=self._renew_loop, name="aivi-lease-renewal", daemon=True)
            self._thread.start()
        except Exception:
            self.__exit__(Exception, None, None)
            raise
        return self

    @staticmethod
    def _renew_interval(claim: dict[str, Any]) -> float:
        ttl = claim["lease"]["expires_at"] - claim["server_time"]
        return min(_interval(claim["renew_after"]), _interval(ttl / 3))

    def _renew_loop(self) -> None:
        try:
            while not self._stop.wait(self._renew_interval(self.snapshot)):
                claim = self._streams._post(f"streams/leases/{self.lease_id}/renew", {}, timeout=5.0)
                with self._guard:
                    self._claim = claim
        except Exception as exc:
            with self._guard:
                self._error = exc
            self._stop.set()

    def check(self) -> None:
        if not self._entered or self._closed:
            raise RuntimeError("租约上下文尚未进入或已关闭")
        with self._guard:
            error = self._error
        if error is not None:
            raise LeaseRenewalError(error) from error

    @property
    def snapshot(self) -> dict[str, Any]:
        """A copy of the most recently observed claim; call refresh() for a fresh read."""
        with self._guard:
            if self._claim is None:
                raise RuntimeError("租约上下文尚未进入")
            return copy.deepcopy(self._claim)

    def refresh(self) -> dict[str, Any]:
        self.check()
        claim = self._streams.get(self.lease_id)
        with self._guard:
            self._claim = claim
        self.check()
        return claim

    def wait_ready(self, *, timeout: float = 90.0) -> dict[str, Any]:
        """Poll until ready plus nonempty URL. Renewal continues while waiting."""
        deadline = time.monotonic() + _positive(timeout, "timeout")
        while True:
            self.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WaitTimeout("等待视频输出超时")
            claim = self._streams._client._request(
                "GET", f"streams/leases/{self.lease_id}", timeout=min(remaining, 10.0)
            )
            with self._guard:
                self._claim = claim
            self.check()
            output = claim.get("output")
            if not isinstance(output, dict):
                raise ProtocolError("租约响应缺少 output")
            if output.get("state") == "ready" and output.get("url"):
                return claim
            if claim.get("resource", {}).get("state") in {"failed", "closed"}:
                raise AiviError("源流已失败或关闭，请查询流资源诊断")
            self._stop.wait(min(_interval(claim.get("poll_after")), max(0, deadline - time.monotonic())))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join()
        if self._claim is None:
            return
        try:
            self._streams.release(self.lease_id)
        except Exception as exc:
            self.cleanup_error = exc
            raise
        finally:
            client = self._streams._client
            with client._lock:
                client._leases.discard(self)

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        try:
            self.close()
        except Exception:
            if exc_type is None:
                raise
