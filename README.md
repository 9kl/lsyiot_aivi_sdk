# lsyiot-aivi-sdk

AIVI 视频平台的 Python SDK，覆盖 API Key 授权的 19 个 `/api/v1` 接口。
支持通道、流租约、录像查询与回放控制、云台、预置点、设备健康、看守位、事件和国标抓拍。

## 安装与配置

```bash
pip install lsyiot-aivi-sdk
```

Python 3.10 及以上。SDK 为同步客户端，复用 HTTP 连接。

在服务端环境设置 `AIVI_BASE_URL` 和 `AIVI_API_KEY`；密钥由平台 **API Key** 页面创建。
`AIVI_BASE_URL` 可以是平台根地址，也可以以 `/api/v1` 结尾。不要把密钥放进客户端应用或源码。

```python
from lsyiot_aivi_sdk import AiviClient

with AiviClient() as client:  # 读取环境变量
    channels = client.channels.list()
    for channel in channels:
        print(channel["id"], channel["name"], channel["gb_channel_id"])
```

也可以传入 `AiviClient(base_url="https://aivi.example.com", api_key=secret)`。
`channel_id` 是通道列表的整数 `id`，不是 20 位国标编号。

## 完整播放流程与接口

```text
获取通道 → 申请流租约 → 查询租约与视频输出 → 视频就绪后播放 → 停止播放并释放租约
                 └──────── 等待视频和播放期间持续续租，可选附带运行反馈 ────────┘
```

**续租从申请成功后就开始调度，与状态查询并行；等待视频时也要续租。**
下表 SDK 方法均以 `client.` 开头；HTTP 接口由 SDK 自动携带 `Authorization: Bearer ${AIVI_API_KEY}`。
获取通道需要 `channels:read` 权限，租约相关接口需要 `streams:lease` 权限。

| 步骤 | SDK 方法 | HTTP 接口 | 调用时机与处理 |
| --- | --- | --- | --- |
| 1. 获取通道 | `channels.list()` | `GET /api/v1/channels` | 取得平台整数 `channel_id`；已有 ID 时可跳过。 |
| 2. 申请流租约 | `streams.acquire(channel_id, request_key=..., format="flv")` | `POST /api/v1/streams/leases` | 保存 `lease.lease_id`。申请成功表示取得租约，视频可能尚未就绪。 |
| 3. 查询租约与视频输出 | `streams.get(lease_id)` | `GET /api/v1/streams/leases/{lease_id}` | 按返回的 `poll_after` 秒查询；只有 `output.state == "ready"` 且 `output.url` 非空时开始播放。查询不会续租。 |
| 4. 播放视频 | 将 `claim["output"]["url"]` 交给播放器或解码器 | 读取返回的 FLV / RTSP / HLS 媒体地址 | SDK 管理租约，播放器负责拉流和显示。平台 API Key 仅用于平台接口鉴权。 |
| 5. 持续续租，可选附带运行反馈 | `streams.renew(lease_id, ...)` | `POST /api/v1/streams/leases/{lease_id}/renew` | 按返回的 `renew_after` 秒调度；可传空对象 `{}`。等待视频、播放期间以及暂停回放时都要保持续租。 |
| 6. 停止播放并释放租约 | `streams.release(lease_id)` | `POST /api/v1/streams/leases/{lease_id}/release` | 先停止本消费者读取视频，再停止续租并释放。释放请求体为 `{}`，建议放入 `finally` 或使用租约上下文。 |

申请、查询和续租均返回完整租约数据。直接调用 HTTP 时读取响应的 `data`，SDK 已解包，可以直接读取：

| 返回字段 | 用途 |
| --- | --- |
| `lease.lease_id` / `lease.expires_at` | 本消费者的租约标识 / 到期 Unix 秒时间戳。 |
| `output.state` / `output.url` | 判断视频能否消费 / 取得播放地址。不能只凭 SIP 会话成功判断视频已就绪。 |
| `poll_after` / `renew_after` | 下次状态查询 / 续租的建议间隔，单位为秒；使用最新响应值。 |
| `resource.generation` / `output.generation` | 源流 / 输出代次；播放期间变化时，重新等待输出就绪、读取地址并重连播放器。 |

运行反馈可随续租提交 `worker_state`、`progress`、`last_frame_at`、`generation`、`output_generation`。
这些字段描述消费者的实际工作情况；只有确实在解码/处理视频时才报告 `running`，`last_frame_at` 填最近实际产出帧的时间，代次填写消费者已确认的值。
不附带运行反馈仍可维持租约；续租成功本身不代表已播放出画面。

播放期间继续按 `poll_after` 观察输出状态和代次；输出不可用时等待恢复，不把旧 URL 当作视频仍正常的依据。
租约到期或结束后查询/续租返回 HTTP 410，应使用新的 `request_key` 重新申请。
释放一个租约不会关闭其他消费者仍在使用的源流；最后一个租约结束后，平台按空闲释放策略回收。

使用下面的自动租约上下文时，进入 `with client.streams.lease(...)` 完成申请，`lease.wait_ready()` 完成就绪查询，
后台线程持续续租，退出 `with` 完成释放。播放期间应保持在此上下文内，并用 `lease.refresh()` 获取最新状态。

## 消费视频：自动管理租约

```python
import uuid
from lsyiot_aivi_sdk import AiviClient

with AiviClient() as client:
    with client.streams.lease(
        channel_id=12,
        request_key=uuid.uuid4().hex,
        format="rtsp",
        consumer_type="ai_task",
    ) as lease:
        claim = lease.wait_ready(timeout=90)
        stream_url = claim["output"]["url"]
        # 在此启动消费者，使用 stream_url 读取视频。
        # 消费循环中调用 lease.check()，及时发现后台续租失败。
        # 定期 lease.refresh()；源流或输出代次变化后由消费者重新连接。
        # 离开 with 前停止消费者；离开后自动释放本租约。
```

SDK 在此上下文内运行独立续租线程，按服务端 `renew_after` 和剩余 TTL 续租，发送空对象 `{}`。
不会自动报告“运行中”、解码进度或确认代次。释放只影响本消费者；消费者异常退出时仍由平台 TTL 回收。
关闭客户端会先停止其托管租约并释放，再关闭连接池。

`wait_ready()` 仅在 `output.state=ready` 且 URL 非空时返回，返回完整租约数据。
等待超时抛出 `WaitTimeout`。续租失败后停止后台续租，`check()`、`refresh()`、`wait_ready()` 抛出 `LeaseRenewalError`。
SDK 不负责视频解码、AI 任务、播放进度或断流重连。消费者应比较 `resource.generation`、`output.generation`，并重新取得 URL。

`format` 选择 `flv/rtsp/hls`，`video_codec` 选择 `original/h264/h265`，`stream_number` 为摄像机主/子码流。
不传 `media_transport` 时跟随平台通道默认配置，实际结果见 `resource.media_transport`；需要时可明确传 `udp/tcp`。
可选参数为 `None` 时不发送，保留平台默认行为。

## 手动管理租约与回放

以下展示各阶段的方法调用；实际接入时，应按上表调度查询和续租，并在播放结束后释放。

```python
claim = client.streams.acquire(12, request_key="task-001", format="flv")
lease_id = claim["lease"]["lease_id"]
claim = client.streams.get(lease_id)  # 查询不续租
claim = client.streams.renew(lease_id)  # 按 renew_after 持续调用
# 确有消费产出时，可以附带真实反馈：
# client.streams.renew(lease_id, worker_state="running", last_frame_at=unix_seconds)
client.streams.release(lease_id)
```

同一逻辑申请在结果不确定时使用原 `request_key` 重试；新业务或已结束的租约使用新值。
SDK 不自动重试 HTTP 请求，避免重复云台、预置点、看守位等设备操作。

录像回放复用上述租约流程：**查询录像 → 携带回放时间申请租约 → 等待输出就绪 → 播放并持续续租 → 释放租约**。
查询录像目录不会自动开始回放，相关接口如下：

| 操作 | SDK 方法 | HTTP 接口 |
| --- | --- | --- |
| 查询录像目录 | `records.query(channel_id, start, end)` | `POST /api/v1/records/query` |
| 申请回放租约 | `streams.acquire(..., playback={"start": ..., "end": ...})` 或 `streams.lease(...)` | `POST /api/v1/streams/leases` |
| 暂停、继续、跳转、倍速 | `streams.control_playback(lease_id, command, ...)` | `POST /api/v1/streams/leases/{lease_id}/playback` |

```python
records = client.records.query(12, "2026-12-01T08:00:00+08:00", "2026-12-01T09:00:00+08:00")
# 检查 complete/timed_out/truncated；超时或部分列表不等于“没有录像”。
with client.streams.lease(
    12,
    request_key="playback-001",
    playback={
        "start": "2026-12-01T08:00:00+08:00",
        "end": "2026-12-01T08:10:00+08:00",
    },
) as lease:
    claim = lease.wait_ready()
    # 用 claim["output"]["url"] 播放；以下为控制示例。
    client.streams.control_playback(lease.lease_id, "pause")
    client.streams.control_playback(lease.lease_id, "seek", position=60)
    client.streams.control_playback(lease.lease_id, "scale", speed=2)
    client.streams.control_playback(lease.lease_id, "resume")
```

回放独占播放位置，暂停时仍需续租。`position` 是距回放开始的秒数。
录像和事件查询支持 ISO 时间字符串或含时区的 `datetime`；`playback.start/end` 使用含时区的 ISO 字符串。

## 19 个接口调用参考

下面的示例按需放入 `with AiviClient() as client:` 中执行，使用实际授权的 `channel_id`。
`lease_id`、`snapshot_id`、`image_id` 分别取自申请租约、创建抓拍和查询抓拍结果的响应。
除图片下载与 OpenAPI 外，SDK 直接返回 HTTP 响应中的 `data`，无需再访问一层 `data`。

<!-- api:routes:start -->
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
<!-- api:routes:end -->

### 1. 获取授权通道

```python
channels = client.channels.list()
for channel in channels:
    print(channel["id"], channel["name"], channel["status"])
```

无请求参数。返回通道列表，包含 `id`、`gb_channel_id`、设备及节点名称、`default_media_transport`。
后续接口使用整数 `id`；通道在授权列表中不代表摄像机当前在线。

### 2. 申请流租约

```python
import uuid

request_key = uuid.uuid4().hex  # 本次业务保存此值，结果不确定时用原值重试
claim = client.streams.acquire(
    12,
    request_key=request_key,
    format="flv",
    video_codec="original",
    consumer_type="web_viewer",
)
lease_id = claim["lease"]["lease_id"]
```

必填 `channel_id`、`request_key`，其余参数如下。返回 `lease`、`resource`、`output` 和查询/续租间隔。

| 可选参数 | 含义与默认行为 |
| --- | --- |
| `format` | 输出协议：`flv`（默认）、`rtsp`、`hls`。 |
| `video_codec` | 输出编码：`original`（默认）、`h264`、`h265`；源码流已满足要求时直接复用。 |
| `stream_number` | 摄像机原生码流编号，0 主码流、1 子码流，范围 0–255；省略采用设备默认值。 |
| `media_transport` | 摄像机到媒体服务的 `udp/tcp`；省略使用通道默认值，通道未指定时使用平台默认值。 |
| `consumer_type` | `web_viewer`（默认）、`ai_task`、`compositor`、`recording`、`forwarding`、`other`。 |
| `consumer_id` / `label` | 消费者业务标识 / 显示名称，各 1–128 字符。 |
| `playback` | `{"start": 含时区的时间, "end": 含时区的时间}`；填写时申请录像回放，省略为实时流。 |

`request_key` 为 1–128 字符，在同一 API Key 下用于幂等；租约已结束后不能用原值创建新业务。
收到申请结果后开始续租，按流程等待输出就绪。

### 3. 查询租约与视频输出

```python
claim = client.streams.get(lease_id)
if claim["output"]["state"] == "ready" and claim["output"]["url"]:
    stream_url = claim["output"]["url"]  # 交给播放器或解码器
```

按 `poll_after` 持续查询。此接口不续租；租约到期或结束返回 410。
播放期间仍需观察状态和代次，以便处理输出重建。

### 4. 续租，可选附带运行反馈

```python
claim = client.streams.renew(lease_id)  # 仅保活，HTTP 请求体为 {}
```

按 `renew_after` 持续调用；返回更新后的完整租约数据。需要反馈时，可在同一次续租中传入：

```python
claim = client.streams.renew(
    lease_id,
    worker_state="running",
    progress="已处理 120 帧",
    last_frame_at=last_frame_unix,             # 最近真实产出帧的 Unix 秒
    generation=confirmed_source_generation,   # 消费者已确认的源流代次
    output_generation=confirmed_output_generation,
)
```

上述变量由消费者根据实际处理情况提供。`worker_state` 可选 `unknown/waiting/running/paused/failed`；
`progress` 最多 256 字符。代次不能大于平台当前值，`last_frame_at` 不能超过服务端当前时间 60 秒。

### 5. 释放租约

```python
result = client.streams.release(lease_id)
print(result["ok"], result["lease_id"])
```

停止本消费者和续租后调用，请求体为 `{}`。对本 Key 的租约可重复释放，不影响其他消费者的租约。

### 6. 控制录像回放

```python
client.streams.control_playback(lease_id, "pause")
client.streams.control_playback(lease_id, "resume")
client.streams.control_playback(lease_id, "seek", position=60)
client.streams.control_playback(lease_id, "scale", speed=2)
```

以上是四种独立操作，按需调用，租约必须是已就绪的录像回放。
`pause/resume` 只传命令；`seek` 必填距回放起点的 `position` 秒数，须小于总时长；
`scale` 必填 `speed`，可选 `0.25/0.5/1/2/4`。返回 `playback`，其中 `position` 为平台估计值。暂停仍需续租。

### 7. 查询设备录像

```python
result = client.records.query(
    12,
    "2026-12-01T08:00:00+08:00",
    "2026-12-01T09:00:00+08:00",
    type="all",
    stream_number=0,
)
print(result["complete"], result["timed_out"], result["records"])
```

必填 `channel_id`、`start`、`end`，时间须含时区，最多 31 天。
`type` 可选 `all/time/alarm/manual`，默认 `all`；`stream_number` 省略时不限定码流。
检查 `complete/timed_out/truncated`，部分结果或超时不能当作没有录像；`total` 未确认时为 `null`。
条目 `start/end` 是设备当地时间，`start_unix/end_unix` 为换算后的 Unix 秒。此接口只查目录。

### 8. 云台控制

```python
result = client.ptz.control(12, "left", speed=64, duration_ms=500)
# 松开方向控制时发送停止：
client.ptz.control(12, "stop")
```

必填 `channel_id`、`command`。命令为 `up/down/left/right/up_left/up_right/down_left/down_right/zoom_in/zoom_out/stop`。
`speed` 为 1–255，默认 64；`duration_ms` 为 100–1500，默认 500，并受网关上限约束。
返回 `state=sent` 只表示已发送信令，不保证机械动作完成；控制请求不自动重试。

### 9. 查询预置点

```python
result = client.presets.query(12)
print(result["presets"])
```

返回 `presets` 列表，条目含 `preset_id`、`name`，同时包含 `total/complete/timed_out`。
超时的部分结果不代表完整列表。预置点保存在摄像机中，无需先申请视频租约。

### 10. 保存、调用或删除预置点

```python
# 按需选择一种操作：
client.presets.control(12, "set", preset_id=1, name="大门")
client.presets.control(12, "goto", preset_id=1)
client.presets.control(12, "delete", preset_id=1)
```

必填 `channel_id`、`action`、`preset_id`（1–255）。`set` 保存当前位置并覆盖同编号预置点；
`name` 仅 `set` 可填，最多 64 字符，设备可能不支持名称设置。
返回 `state=accepted` 表示设备 SIP 已接收；保存/删除后查询列表，调用后查看画面确认。

### 11. 查询设备状态、存储卡或看守位

```python
status = client.device_health.query(12, "status")
storage = client.device_health.query(12, "storage")
home = client.device_health.query(12, "home")
```

`operation` 可选 `status/storage/home`，SDK 默认 `status`。
返回 `state`、`data`、`channel_id`、`checked_at`；`data` 随查询类型分别为设备状态、`cards` 列表或看守位配置。
必须先检查 `state == "success"`；`timeout` 是未确认，不等于不支持，HTTP 200 也不保证查询成功。

### 12. 读取能力记录与看守位修改历史

```python
detail = client.device_health.detail(12)
print(detail["capabilities"], detail["history"], detail["firmware"])
```

读取平台已保存的证据，不向摄像机发起新查询。
`capabilities[].conclusion` 为 `unknown/supported/unsupported`，`last_result` 表示最近结果；
`history` 为该通道最近 20 次看守位修改记录。尚未查询的能力不能当作不支持。

### 13. 修改看守位并读回确认

```python
home = client.device_health.query(12, "home")
if home["state"] == "success":
    result = client.home_position.apply(
        12,
        expected=home["data"],
        settings={"enabled": 1, "reset_time": 60, "preset_index": 1},
    )
    print(result["state"], result["message"])
```

`expected` 完整传入最近一次成功查询的配置；`settings.enabled=1` 时须提供 `reset_time`（1–86400 秒）
和 `preset_index`（0–255）。关闭时使用 `settings={"enabled": 0}`。
返回 `verified` 表示读回确认生效，`unchanged` 表示无需修改，`conflict` 表示配置基线已变化、未下发；
`mismatch/unconfirmed` 应重新查询核实，不能直接视为成功或自动重发。

### 14. 查询通道事件

```python
result = client.events.query(
    12,
    page=1,
    source="gb28181",
    state="new",
    start="2026-12-01T00:00:00Z",
    end="2026-12-02T00:00:00Z",
)
print(result["page"], result["total"], result["items"])
```

只有 `channel_id` 必填。`page` 默认 1，每页 50 条；`source` 可选 `gb28181/worker/system`，
`state` 可选 `new/acknowledged/resolved`。不传筛选项表示不限定。
`start/end` 按平台接收时间筛选，含边界，接受 UTC `Z` 或显式时区偏移；事件的 `occurred_at` 是来源上报时间。

### 15. 创建国标抓拍任务

```python
import uuid

job = client.snapshots.create(12, request_key=uuid.uuid4().hex, count=1, interval=1)
snapshot_id = job["snapshot_id"]
```

必填 `channel_id`、`request_key`（1–128 字符）；`count` 为 1–10，默认 1；`interval` 为连拍间隔秒数，1–60，默认 1。
返回的是任务，不是图片，按 `poll_after` 查询后续结果；相同申请的幂等重试使用原 `request_key`。
管理员须先在 **Nodes → 国标抓拍 → 抓拍上传地址** 配置摄像机可访问的平台地址，否则返回 422。
抓拍无需租流，同通道最多一个待完成任务。

### 16. 查询本 Key 的抓拍记录

```python
result = client.snapshots.query(12, page=1)
print(result["page"], result["total"], result["items"])
```

必填 `channel_id`，`page` 默认 1，每页 20 条。仅返回当前 API Key 创建且仍在授权通道范围内的任务。

### 17. 查询抓拍结果

```python
result = client.snapshots.get(snapshot_id)
print(result["state"], result["message"], result["images"])
```

按 `poll_after` 继续查询，任务结束时该值为 `None`。
`completed` 表示图片已校验且与设备完成通知一致，`partial` 表示部分结果或缺少确认，`failed` 表示失败。
`images` 中包含后续下载所需的 `image_id`、设备文件标识、尺寸和接收时间。
SDK 还提供 `client.snapshots.wait(snapshot_id, timeout=120)` 封装此接口的轮询；返回后仍需检查终态，等待超时不会取消任务。

### 18. 下载抓拍图片

```python
from pathlib import Path

result = client.snapshots.get(snapshot_id)
for image in result["images"]:
    content = client.snapshots.image(snapshot_id, image["image_id"])
    Path(f"{image['image_id']}.jpg").write_bytes(content)
```

必填 `snapshot_id`、`image_id`。HTTP 成功响应为 `image/jpeg`，SDK 返回 `bytes`；失败仍抛出 `APIError`。
下载需要 `snapshots:read` 权限，不能把任务标识当作公开图片链接。

### 19. 下载 OpenAPI 文档

```python
import json
from pathlib import Path

spec = client.openapi()
Path("aivi-openapi.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
```

任意有效 API Key 均可调用。返回 OpenAPI 3.0 文档字典，包含请求约束、响应结构和示例，
不包裹 `{code, message, data, error, request_id}` 业务响应结构。

## 错误与连接配置

```python
from lsyiot_aivi_sdk import APIError, RequestTimeout, TransportError

try:
    result = client.device_health.query(12)
except APIError as exc:
    print(exc.status_code, exc.code, exc.request_id, str(exc))
except RequestTimeout:
    # 控制结果可能不确定，先查询确认，不盲目重发。
    pass
except TransportError:
    pass
```

正常 JSON 方法返回平台响应的 `data`，保留其字段和业务状态；`openapi()` 返回原始标准文档。
`APIError` 提供 HTTP 状态、业务错误码、请求标识。`ProtocolError` 表示响应格式异常。

默认 HTTP 读取超时 120 秒，以容纳看守位“读前、写入、读回”过程；连接/连接池等待为 5 秒，写入为 10 秒。
这些是分阶段超时，不是整次请求的硬截止时间。可传 `timeout=45` 调整读取超时。
托管续租请求各阶段超时 5 秒；退出等待进行中的续租完成，再释放，避免续租与释放竞争。
若业务代码已抛异常，清理失败不会覆盖原异常，可从 `lease.cleanup_error` 查看；租约最终由 TTL 回收。

默认不读取代理环境变量（`trust_env=False`）、不跟随重定向，HTTPS 校验开启。
如部署需要系统代理，可显式 `trust_env=True`。密钥仅发送至配置的平台，播放地址由消费者自行使用。

## 接口覆盖与开发

本页已包含完整接口清单和调用示例，源码包中另有 `docs/api.md` 清单和 `docs/releasing.md` 发布说明。
本 SDK 只包含 API Key 的对外接口；管理端登录接口、独立 Worker 注册/执行凭证接口不在此客户端范围内。

```bash
uv sync
uv run pytest
uv run ruff check .
uv build
uv run twine check dist/*
```
