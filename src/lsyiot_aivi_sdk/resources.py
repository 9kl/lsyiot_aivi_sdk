"""One explicit method per public API operation. None omits an optional field."""

from __future__ import annotations

import math
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .exceptions import ProtocolError, WaitTimeout
from .types import (
    ConsumerType,
    EventSource,
    EventState,
    HealthOperation,
    HomePosition,
    MediaFormat,
    MediaTransport,
    PlaybackCommand,
    PlaybackRange,
    PresetAction,
    PtzCommand,
    RecordType,
    VideoCodec,
    WorkerState,
)

if TYPE_CHECKING:
    from .client import AiviClient
    from .lease import ManagedLease


def _channel(value: int) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("channel_id 必须为平台通道列表中的正整数 ID，不是国标编号")
    return value


def _identity(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("资源标识必须为平台返回的 32 位小写十六进制 ID")
    return value


def _payload(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _time(value: str | datetime | None) -> str | None:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("datetime 必须包含时区")
        return value.isoformat()
    return value


def _positive(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} 必须为有限正数")
    return float(value)


def _interval(value: Any) -> float:
    try:
        return max(0.05, _positive(value, "服务器查询间隔"))
    except ValueError:
        raise ProtocolError("服务器返回了无效的查询或续租间隔") from None


class _Resource:
    def __init__(self, client: AiviClient):
        self._client = client

    def _post(self, path: str, body: dict[str, Any], *, timeout: float | None = None) -> Any:
        return self._client._request("POST", path, body, timeout=timeout)


class Channels(_Resource):
    def list(self) -> list[dict[str, Any]]:
        """List channels accessible to this API Key."""
        return self._client._request("GET", "channels")


class Streams(_Resource):
    def acquire(
        self,
        channel_id: int,
        *,
        request_key: str,
        format: MediaFormat | None = None,
        video_codec: VideoCodec | None = None,
        media_transport: MediaTransport | None = None,
        stream_number: int | None = None,
        consumer_id: str | None = None,
        label: str | None = None,
        consumer_type: ConsumerType | None = None,
        playback: PlaybackRange | None = None,
    ) -> dict[str, Any]:
        """Acquire without blocking for video. Reuse request_key for an uncertain retry."""
        return self._post(
            "streams/leases",
            _payload(
                channel_id=_channel(channel_id),
                request_key=request_key,
                format=format,
                video_codec=video_codec,
                media_transport=media_transport,
                stream_number=stream_number,
                consumer_id=consumer_id,
                label=label,
                consumer_type=consumer_type,
                playback=playback,
            ),
        )

    def get(self, lease_id: str) -> dict[str, Any]:
        """Read status; this does not renew the lease."""
        return self._client._request("GET", f"streams/leases/{_identity(lease_id)}")

    def renew(
        self,
        lease_id: str,
        *,
        worker_state: WorkerState | None = None,
        progress: str | None = None,
        last_frame_at: float | None = None,
        generation: int | None = None,
        output_generation: int | None = None,
    ) -> dict[str, Any]:
        """Renew; running feedback is optional and never inferred by the SDK."""
        return self._post(
            f"streams/leases/{_identity(lease_id)}/renew",
            _payload(
                worker_state=worker_state,
                progress=progress,
                last_frame_at=last_frame_at,
                generation=generation,
                output_generation=output_generation,
            ),
        )

    def release(self, lease_id: str) -> dict[str, Any]:
        """Release only this consumer's lease."""
        return self._post(f"streams/leases/{_identity(lease_id)}/release", {})

    def control_playback(
        self,
        lease_id: str,
        command: PlaybackCommand,
        *,
        position: float | None = None,
        speed: float | None = None,
    ) -> dict[str, Any]:
        """pause/resume: command only; seek: position seconds; scale: speed."""
        return self._post(
            f"streams/leases/{_identity(lease_id)}/playback",
            _payload(command=command, position=position, speed=speed),
        )

    def lease(
        self,
        channel_id: int,
        *,
        request_key: str,
        format: MediaFormat | None = None,
        video_codec: VideoCodec | None = None,
        media_transport: MediaTransport | None = None,
        stream_number: int | None = None,
        consumer_id: str | None = None,
        label: str | None = None,
        consumer_type: ConsumerType | None = None,
        playback: PlaybackRange | None = None,
    ) -> ManagedLease:
        """Create a context manager that acquires, renews in a thread, then releases."""
        from .lease import ManagedLease

        return ManagedLease(
            self,
            _payload(
                channel_id=_channel(channel_id),
                request_key=request_key,
                format=format,
                video_codec=video_codec,
                media_transport=media_transport,
                stream_number=stream_number,
                consumer_id=consumer_id,
                label=label,
                consumer_type=consumer_type,
                playback=playback,
            ),
        )


class Records(_Resource):
    def query(
        self,
        channel_id: int,
        start: str | datetime,
        end: str | datetime,
        *,
        type: RecordType | None = None,
        stream_number: int | None = None,
    ) -> dict[str, Any]:
        """Check complete/timed_out/truncated; HTTP success may contain a partial list."""
        return self._post(
            "records/query",
            _payload(
                channel_id=_channel(channel_id),
                start=_time(start),
                end=_time(end),
                type=type,
                stream_number=stream_number,
            ),
        )


class Ptz(_Resource):
    def control(
        self,
        channel_id: int,
        command: PtzCommand,
        *,
        speed: int | None = None,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        """SIP sent does not confirm motion. Send stop when the user releases the control."""
        return self._post(
            "ptz",
            _payload(channel_id=_channel(channel_id), command=command, speed=speed, duration_ms=duration_ms),
        )


class Presets(_Resource):
    def query(self, channel_id: int) -> dict[str, Any]:
        return self._post("presets/query", {"channel_id": _channel(channel_id)})

    def control(
        self, channel_id: int, action: PresetAction, preset_id: int, *, name: str | None = None
    ) -> dict[str, Any]:
        """set overwrites a device preset; accepted does not mean the camera has arrived."""
        return self._post(
            "presets/control",
            _payload(channel_id=_channel(channel_id), action=action, preset_id=preset_id, name=name),
        )


class DeviceHealth(_Resource):
    def query(self, channel_id: int, operation: HealthOperation = "status") -> dict[str, Any]:
        """state=timeout is an uncertain business result, not an SDK exception."""
        return self._post("device-health/query", {"channel_id": _channel(channel_id), "operation": operation})

    def detail(self, channel_id: int) -> dict[str, Any]:
        return self._post("device-health/detail", {"channel_id": _channel(channel_id)})


class HomePositionAPI(_Resource):
    def apply(self, channel_id: int, *, expected: HomePosition, settings: HomePosition) -> dict[str, Any]:
        """Pass the last home query's data as expected. Inspect the returned state."""
        return self._post(
            "home-position/apply",
            {"channel_id": _channel(channel_id), "expected": expected, "settings": settings},
        )


class Events(_Resource):
    def query(
        self,
        channel_id: int,
        *,
        page: int | None = None,
        source: EventSource | None = None,
        state: EventState | None = None,
        start: str | datetime | None = None,
        end: str | datetime | None = None,
    ) -> dict[str, Any]:
        return self._post(
            "events/query",
            _payload(
                channel_id=_channel(channel_id),
                page=page,
                source=source,
                state=state,
                start=_time(start),
                end=_time(end),
            ),
        )


class Snapshots(_Resource):
    def create(
        self, channel_id: int, *, request_key: str, count: int | None = None, interval: int | None = None
    ) -> dict[str, Any]:
        return self._post(
            "snapshots",
            _payload(
                channel_id=_channel(channel_id), request_key=request_key, count=count, interval=interval
            ),
        )

    def query(self, channel_id: int, *, page: int | None = None) -> dict[str, Any]:
        return self._post("snapshots/query", _payload(channel_id=_channel(channel_id), page=page))

    def get(self, snapshot_id: str) -> dict[str, Any]:
        return self._client._request("GET", f"snapshots/{_identity(snapshot_id)}")

    def image(self, snapshot_id: str, image_id: str) -> bytes:
        """Authenticated JPEG download; returns bytes, never follows a media URL."""
        return self._client._request(
            "GET", f"snapshots/{_identity(snapshot_id)}/images/{_identity(image_id)}", mode="jpeg"
        )

    def wait(self, snapshot_id: str, *, timeout: float = 120.0) -> dict[str, Any]:
        """Wait for completed/partial/failed. The caller must inspect the terminal state."""
        path = f"snapshots/{_identity(snapshot_id)}"
        deadline = time.monotonic() + _positive(timeout, "timeout")
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WaitTimeout("等待抓拍结果超时；任务仍可通过 snapshot_id 查询")
            result = self._client._request("GET", path, timeout=min(remaining, 10.0))
            if result.get("state") in {"completed", "partial", "failed"}:
                return result
            time.sleep(min(_interval(result.get("poll_after")), max(0, deadline - time.monotonic())))
