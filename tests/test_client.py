import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft4Validator

from lsyiot_aivi_sdk import AiviClient, APIError, ProtocolError, RequestTimeout, TransportError

SPEC = json.loads((Path(__file__).parent / "fixtures/openapi.json").read_text(encoding="utf8"))
ID = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"
JPEG = b"\xff\xd8\xff\xe0jpeg-fixture\xff\xd9"
CASES = {
    "listChannels": ("channels.list", (), {}),
    "acquireLease": (
        "streams.acquire",
        (12,),
        {"request_key": "job", "stream_number": 0, "format": "rtsp", "media_transport": "tcp"},
    ),
    "getLease": ("streams.get", (ID,), {}),
    "renewLease": (
        "streams.renew",
        (ID,),
        {"worker_state": "running", "generation": 0, "output_generation": 0, "last_frame_at": 0},
    ),
    "releaseLease": ("streams.release", (ID,), {}),
    "controlPlayback": ("streams.control_playback", (ID, "seek"), {"position": 0}),
    "queryRecords": (
        "records.query",
        (12, "2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z"),
        {"type": "all", "stream_number": 0},
    ),
    "controlPtz": ("ptz.control", (12, "left"), {"speed": 64, "duration_ms": 500}),
    "queryPresets": ("presets.query", (12,), {}),
    "controlPreset": ("presets.control", (12, "goto", 1), {}),
    "queryDeviceHealth": ("device_health.query", (12, "home"), {}),
    "getDeviceCapabilities": ("device_health.detail", (12,), {}),
    "applyHomePosition": (
        "home_position.apply",
        (12,),
        {
            "expected": {"enabled": 0, "reset_time": None, "preset_index": None},
            "settings": {"enabled": 1, "reset_time": 60, "preset_index": 1},
        },
    ),
    "queryEvents": (
        "events.query",
        (12,),
        {"source": "system", "state": "new", "start": "2026-12-01T00:00:00Z", "page": 1},
    ),
    "createSnapshot": ("snapshots.create", (24,), {"request_key": "capture", "count": 1, "interval": 1}),
    "listSnapshots": ("snapshots.query", (24,), {"page": 1}),
    "getSnapshot": ("snapshots.get", (ID,), {}),
    "getSnapshotImage": ("snapshots.image", (ID, OTHER), {}),
    "getOpenApi": ("openapi", (), {}),
}


def schema(value):
    if isinstance(value, list):
        return [schema(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {k: schema(v) for k, v in value.items() if k != "nullable"}
    if value.get("nullable") and "type" in result:
        result["type"] = [result["type"], "null"]
    return result


def operations():
    return {
        op["operationId"]: (path, verb, op)
        for path, verbs in SPEC["paths"].items()
        for verb, op in verbs.items()
    }


def envelope(data):
    return {"code": 0, "message": "ok", "data": data, "error": None, "request_id": "test-request"}


@pytest.mark.parametrize("operation", list(CASES))
def test_every_endpoint_matches_platform_contract(operation):
    assert set(CASES) == set(operations())
    path, verb, op = operations()[operation]
    code = 202 if "202" in op["responses"] else 200
    content = op["responses"][str(code)]["content"]
    expected = (
        SPEC
        if operation == "getOpenApi"
        else JPEG
        if operation == "getSnapshotImage"
        else content["application/json"]["example"]["data"]
    )
    called = []

    def handler(request):
        called.append(request)
        assert request.method == verb.upper()
        assert request.url.path == path.format(lease_id=ID, snapshot_id=ID, image_id=OTHER)
        assert request.headers["Authorization"] == "Bearer test-secret"
        assert request.headers["User-Agent"].startswith("lsyiot-aivi-sdk/")
        if verb == "post":
            Draft4Validator(schema(op["requestBody"]["content"]["application/json"]["schema"])).validate(
                json.loads(request.content)
            )
        else:
            assert not request.content
        if operation == "getSnapshotImage":
            return httpx.Response(code, content=JPEG, headers={"Content-Type": "image/jpeg; charset=binary"})
        return httpx.Response(code, json=SPEC if operation == "getOpenApi" else envelope(expected))

    with AiviClient(
        "https://aivi.example.com", "test-secret", transport=httpx.MockTransport(handler)
    ) as client:
        method, args, kwargs = CASES[operation]
        call = client
        for part in method.split("."):
            call = getattr(call, part)
        assert call(*args, **kwargs) == expected
    assert len(called) == 1


def test_defaults_and_empty_renew_do_not_override_channel_settings():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=envelope({}))

    with AiviClient(
        "https://aivi.example.com/api/v1/", "test-secret", transport=httpx.MockTransport(handler)
    ) as c:
        c.streams.acquire(12, request_key="retry-same")
        c.streams.renew(ID)
        c.streams.acquire(12, request_key="retry-same")
    assert bodies == [
        {"channel_id": 12, "request_key": "retry-same"},
        {},
        {"channel_id": 12, "request_key": "retry-same"},
    ]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 410, 422, 429, 502, 504])
def test_api_errors_preserve_request_id_without_retrying(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status,
            json={"code": -1, "message": "denied test-secret", "request_id": "lookup-me", "data": None},
        )

    with AiviClient("https://aivi.example.com", "test-secret", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(APIError) as err:
            c.ptz.control(12, "left")
    assert len(calls) == 1 and err.value.status_code == status and err.value.request_id == "lookup-me"
    assert "test-secret" not in str(err.value)


@pytest.mark.parametrize(
    "failure,expected", [(httpx.ConnectError, TransportError), (httpx.ReadTimeout, RequestTimeout)]
)
def test_network_errors_do_not_repeat_control(failure, expected):
    count = 0

    def handler(request):
        nonlocal count
        count += 1
        raise failure("secret in transport exception", request=request)

    with AiviClient("https://aivi.example.com", "test-secret", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(expected) as err:
            c.presets.control(12, "set", 1)
        assert "secret" not in str(err.value) and "test-secret" not in repr(c)
    assert count == 1


@pytest.mark.parametrize("body", [[], {}, {"code": 0}, {"code": False, "data": {}}, {"data": {}}])
def test_invalid_envelopes_are_protocol_errors(body):
    with AiviClient(
        "https://aivi.example.com",
        "key",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)),
    ) as c:
        with pytest.raises(ProtocolError):
            c.channels.list()


def test_non_json_failure_redirect_and_application_error():
    for response in (
        httpx.Response(502, text="bad gateway"),
        httpx.Response(307, headers={"Location": "https://other.example"}),
        httpx.Response(200, json={"code": -1, "message": "business rejected", "data": None}),
    ):
        calls = []

        def handler(request):
            calls.append(request)
            return response

        with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
            with pytest.raises(APIError):
                c.channels.list()
        assert len(calls) == 1


@pytest.mark.parametrize("state", ["timeout", "mismatch", "conflict", "unconfirmed"])
def test_device_business_outcomes_remain_data(state):
    with AiviClient(
        "https://aivi.example.com",
        "key",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope({"state": state}))),
    ) as c:
        assert c.device_health.query(12)["state"] == state


def test_images_do_not_treat_error_json_as_jpeg():
    responses = [
        httpx.Response(403, json={"code": -1, "message": "denied", "data": None}),
        httpx.Response(200, json=envelope({})),
    ]
    with AiviClient(
        "https://aivi.example.com", "key", transport=httpx.MockTransport(lambda _: responses.pop(0))
    ) as c:
        with pytest.raises(APIError):
            c.snapshots.image(ID, OTHER)
        with pytest.raises(ProtocolError):
            c.snapshots.image(ID, OTHER)


@pytest.mark.parametrize("identity", ["../other", "https://other.example", "A" * 32, "", "a" * 33])
def test_identity_cannot_change_request_destination(identity):
    with AiviClient(
        "https://aivi.example.com",
        "key",
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request")),
    ) as c:
        with pytest.raises(ValueError):
            c.streams.get(identity)


@pytest.mark.parametrize("value", [True, 0, -1, "34020000001320000001"])
def test_channel_id_must_be_platform_integer(value):
    with AiviClient("https://aivi.example.com", "key") as c:
        with pytest.raises(ValueError):
            c.events.query(value)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.com",
        "https://user:password@example.com",
        "https://example.com?key=x",
        "https://example.com/#key",
    ],
)
def test_invalid_urls_are_rejected(url):
    with pytest.raises(ValueError):
        AiviClient(url, "key")


def test_aware_datetime_and_environment(monkeypatch):
    monkeypatch.setenv("AIVI_BASE_URL", "https://aivi.example.com/prefix/api/v1")
    monkeypatch.setenv("AIVI_API_KEY", "test-secret")

    def handler(request):
        assert request.url.path == "/prefix/api/v1/events/query"
        assert json.loads(request.content)["start"] == "2026-12-01T00:00:00+00:00"
        return httpx.Response(200, json=envelope({}))

    with AiviClient(transport=httpx.MockTransport(handler)) as c:
        c.events.query(12, start=datetime(2026, 12, 1, tzinfo=timezone.utc))
        with pytest.raises(ValueError):
            c.events.query(12, start=datetime(2026, 12, 1))
    c.close()
    with pytest.raises(RuntimeError):
        c.channels.list()


def claim():
    return copy.deepcopy(
        operations()["getLease"][2]["responses"]["200"]["content"]["application/json"]["example"]["data"]
    )
