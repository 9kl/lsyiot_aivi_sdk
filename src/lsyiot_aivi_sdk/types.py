"""Request annotations. Responses preserve the platform's original data dictionaries."""

from typing import Literal, TypedDict

MediaFormat = Literal["flv", "rtsp", "hls"]
VideoCodec = Literal["original", "h264", "h265"]
MediaTransport = Literal["udp", "tcp"]
ConsumerType = Literal["web_viewer", "ai_task", "compositor", "recording", "forwarding", "other"]
WorkerState = Literal["unknown", "waiting", "running", "paused", "failed"]
HealthOperation = Literal["status", "storage", "home"]
PresetAction = Literal["set", "goto", "delete"]
PtzCommand = Literal[
    "up",
    "down",
    "left",
    "right",
    "up_left",
    "up_right",
    "down_left",
    "down_right",
    "zoom_in",
    "zoom_out",
    "stop",
]
PlaybackCommand = Literal["pause", "resume", "seek", "scale"]
RecordType = Literal["all", "time", "alarm", "manual"]
EventSource = Literal["gb28181", "worker", "system"]
EventState = Literal["new", "acknowledged", "resolved"]


class PlaybackRange(TypedDict):
    start: str
    end: str


class HomePosition(TypedDict, total=False):
    enabled: int
    reset_time: int | None
    preset_index: int | None
