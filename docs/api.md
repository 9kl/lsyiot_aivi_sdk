# API 清单

正常 JSON 方法返回 `data`；下载图片返回 `bytes`，`openapi()` 返回完整标准文档。

| SDK 方法（`client.`） | HTTP | 路径 | 权限 |
| --- | --- | --- | --- |
| `channels.list()` | GET | `/api/v1/channels` | channels:read |
| `streams.acquire()` | POST | `/api/v1/streams/leases` | streams:lease |
| `streams.get()` | GET | `/api/v1/streams/leases/{lease_id}` | streams:lease |
| `streams.renew()` | POST | `/api/v1/streams/leases/{lease_id}/renew` | streams:lease |
| `streams.release()` | POST | `/api/v1/streams/leases/{lease_id}/release` | streams:lease |
| `streams.control_playback()` | POST | `/api/v1/streams/leases/{lease_id}/playback` | streams:lease |
| `records.query()` | POST | `/api/v1/records/query` | records:query |
| `ptz.control()` | POST | `/api/v1/ptz` | ptz:control |
| `presets.query()` | POST | `/api/v1/presets/query` | presets:read |
| `presets.control()` | POST | `/api/v1/presets/control` | presets:control |
| `device_health.query()` | POST | `/api/v1/device-health/query` | device-health:read |
| `device_health.detail()` | POST | `/api/v1/device-health/detail` | device-health:read |
| `home_position.apply()` | POST | `/api/v1/home-position/apply` | home:control |
| `events.query()` | POST | `/api/v1/events/query` | events:read |
| `snapshots.create()` | POST | `/api/v1/snapshots` | snapshots:capture |
| `snapshots.query()` | POST | `/api/v1/snapshots/query` | snapshots:read |
| `snapshots.get()` | GET | `/api/v1/snapshots/{snapshot_id}` | snapshots:read |
| `snapshots.image()` | GET | `/api/v1/snapshots/{snapshot_id}/images/{image_id}` | snapshots:read |
| `openapi()` | GET | `/api/v1/openapi.json` | 任意有效 API Key |
