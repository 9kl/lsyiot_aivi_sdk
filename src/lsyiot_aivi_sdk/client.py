"""Synchronous, pooled HTTP client for the API Key protected /api/v1 API."""

from __future__ import annotations

import math
import os
import threading
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from ._version import __version__
from .exceptions import APIError, ProtocolError, RequestTimeout, TransportError

if TYPE_CHECKING:
    from .lease import ManagedLease


class AiviClient:
    """Use as a context manager. base_url is the platform root (or ends in /api/v1).

    timeout is the HTTP read timeout in seconds. Environment proxies are disabled
    by default. No automatic redirects or retries are performed.
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 120.0,
        trust_env: bool = False,
        transport: httpx.BaseTransport | None = None,
    ):
        from .resources import (
            Channels,
            DeviceHealth,
            Events,
            HomePositionAPI,
            Presets,
            Ptz,
            Records,
            Snapshots,
            Streams,
        )

        base_url = base_url if base_url is not None else os.environ.get("AIVI_BASE_URL", "")
        api_key = api_key if api_key is not None else os.environ.get("AIVI_API_KEY", "")
        if not isinstance(base_url, str) or not isinstance(api_key, str):
            raise ValueError("base_url 和 api_key 必须为字符串")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url 必须为 HTTP(S) 平台地址，不能包含凭证、查询参数或片段")
        if not api_key.strip() or any(ch.isspace() for ch in api_key):
            raise ValueError("请提供 api_key 或设置 AIVI_API_KEY；只填密钥，不含 Bearer 前缀")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout 必须为正数")
        root = base_url.rstrip("/")
        self.base_url = root if root.endswith("/api/v1") else root + "/api/v1"
        self._api_key = api_key
        self._http = httpx.Client(
            base_url=self.base_url + "/",
            timeout=httpx.Timeout(timeout, connect=5, pool=5, write=10),
            headers={"Authorization": "Bearer " + api_key, "User-Agent": f"lsyiot-aivi-sdk/{__version__}"},
            trust_env=trust_env,
            follow_redirects=False,
            transport=transport,
        )
        self._leases: set[ManagedLease] = set()
        self._lock = threading.Lock()
        self._closed = False
        self.channels = Channels(self)
        self.streams = Streams(self)
        self.records = Records(self)
        self.ptz = Ptz(self)
        self.presets = Presets(self)
        self.device_health = DeviceHealth(self)
        self.home_position = HomePositionAPI(self)
        self.events = Events(self)
        self.snapshots = Snapshots(self)

    def __repr__(self) -> str:
        return f"AiviClient(base_url={self.base_url!r})"

    def __enter__(self) -> AiviClient:
        if self._closed:
            raise RuntimeError("客户端已关闭")
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        try:
            self.close()
        except Exception:
            if exc_type is None:
                raise

    def close(self) -> None:
        if self._closed:
            return
        first_error = None
        with self._lock:
            handles = list(self._leases)
        for lease in handles:
            try:
                lease.close()
            except Exception as exc:
                first_error = first_error or exc
        self._closed = True
        self._http.close()
        if first_error is not None:
            raise first_error

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        mode: str = "json",
        timeout: float | None = None,
    ) -> Any:
        if self._closed:
            raise RuntimeError("客户端已关闭")
        options: dict[str, Any] = {"json": payload} if payload is not None else {}
        if timeout is not None:
            options["timeout"] = httpx.Timeout(timeout)
        try:
            response = self._http.request(method, path, **options)
        except httpx.TimeoutException:
            raise RequestTimeout("平台请求超时；操作可能已执行，请查询确认") from None
        except httpx.RequestError:
            raise TransportError("无法完成平台请求；请检查连接，操作不会自动重试") from None
        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower().strip()
        if response.is_success and mode == "jpeg":
            if content_type != "image/jpeg" or not response.content.startswith(b"\xff\xd8"):
                raise ProtocolError("图片接口未返回 JPEG")
            return response.content
        try:
            body = response.json()
        except (ValueError, UnicodeDecodeError):
            if not response.is_success:
                raise APIError(
                    f"平台返回 HTTP {response.status_code}", status_code=response.status_code
                ) from None
            raise ProtocolError("平台未返回有效 JSON") from None
        if not response.is_success or (isinstance(body, dict) and "code" in body and body["code"] != 0):
            obj = body if isinstance(body, dict) else {}
            message = str(obj.get("message") or f"平台返回 HTTP {response.status_code}").replace(
                self._api_key, "[redacted]"
            )
            raise APIError(
                message,
                status_code=response.status_code,
                code=obj.get("code"),
                request_id=obj.get("request_id"),
            )
        if mode == "openapi":
            if not isinstance(body, dict) or not all(k in body for k in ("openapi", "info", "paths")):
                raise ProtocolError("平台未返回 OpenAPI 文档")
            return body
        if (
            not isinstance(body, dict)
            or type(body.get("code")) is not int
            or body["code"] != 0
            or "data" not in body
        ):
            raise ProtocolError("平台响应缺少 code=0 或 data")
        return body["data"]

    def openapi(self) -> dict[str, Any]:
        """Download the raw OpenAPI document (not a business envelope)."""
        return self._request("GET", "openapi.json", mode="openapi")
