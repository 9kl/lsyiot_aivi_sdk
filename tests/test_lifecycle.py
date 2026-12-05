import json
import threading

import httpx
import pytest
from test_client import ID, claim, envelope

from lsyiot_aivi_sdk import AiviClient, AiviError, APIError, LeaseRenewalError, ProtocolError, WaitTimeout


def test_managed_lease_renews_without_inventing_worker_feedback_and_releases_last():
    calls = []
    renewed = threading.Event()
    initial = claim()
    initial["renew_after"] = 0.05

    def handler(request):
        calls.append(
            (request.method, request.url.path, json.loads(request.content) if request.content else None)
        )
        if request.url.path.endswith("/renew"):
            renewed.set()
        return httpx.Response(200, json=envelope(initial))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with c.streams.lease(12, request_key="consumer") as lease:
            assert lease.wait_ready()["output"]["url"]
            assert renewed.wait(2)
            lease.check()
            snapshot = lease.snapshot
            snapshot["lease"]["state"] = "modified"
            assert lease.snapshot["lease"]["state"] == "active"
        assert lease._thread is not None and not lease._thread.is_alive()
        lease.close()
    renewals = [body for _, path, body in calls if path.endswith("/renew")]
    assert renewals and all(body == {} for body in renewals)
    assert calls[-1][1].endswith("/release")
    assert sum(path.endswith("/release") for _, path, _ in calls) == 1


def test_release_waits_for_inflight_renewal_and_client_close_releases_handle():
    started, finish = threading.Event(), threading.Event()
    order = []
    initial = claim()
    initial["renew_after"] = 0.05

    def handler(request):
        path = request.url.path
        if path.endswith("/renew"):
            started.set()
            assert finish.wait(3)
            order.append("renew-completed")
        if path.endswith("/release"):
            order.append("released")
        return httpx.Response(200, json=envelope(initial))

    c = AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler))
    lease = c.streams.lease(12, request_key="job").__enter__()
    assert started.wait(2)
    closer = threading.Thread(target=c.close)
    closer.start()
    assert lease._stop.wait(2)
    assert not order
    finish.set()
    closer.join(3)
    assert not closer.is_alive() and order == ["renew-completed", "released"]
    lease.close()


def test_renewal_failure_is_observable_and_is_not_retried():
    initial = claim()
    initial["renew_after"] = 0.05
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/renew"):
            return httpx.Response(410, json={"code": -1, "message": "expired", "request_id": "expired-call"})
        return httpx.Response(200, json=envelope(initial))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with c.streams.lease(12, request_key="job") as lease:
            assert lease._stop.wait(2)
            for action in (lease.check, lease.refresh, lease.wait_ready):
                with pytest.raises(LeaseRenewalError) as err:
                    action()
                assert isinstance(err.value.cause, APIError)
                assert err.value.cause.request_id == "expired-call"
    assert sum(path.endswith("/renew") for path in calls) == 1


def test_wait_requires_ready_and_url_and_keeps_polling_idle():
    reads = []
    sequence = [("idle", ""), ("ready", ""), ("ready", "rtsp://media.example.com/live")]

    def handler(request):
        result = claim()
        result["poll_after"] = 0.05
        if request.method == "GET":
            state, url = sequence.pop(0)
            reads.append(state)
            result["output"].update(state=state, url=url)
        return httpx.Response(200, json=envelope(result))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with c.streams.lease(12, request_key="job") as lease:
            assert lease.wait_ready(timeout=2)["output"]["url"] == "rtsp://media.example.com/live"
    assert reads == ["idle", "ready", "ready"]


@pytest.mark.parametrize("state", ["failed", "closed"])
def test_wait_terminal_resource_failure_releases(state):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        result = claim()
        result["resource"]["state"] = state
        result["output"].update(state="pending", url="")
        return httpx.Response(200, json=envelope(result))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(AiviError):
            with c.streams.lease(12, request_key="job") as lease:
                lease.wait_ready()
    assert calls[-1].endswith("/release")


def test_wait_timeout_still_releases_and_stops_thread():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        result = claim()
        result["output"].update(state="pending", url="")
        result["poll_after"] = 0.05
        return httpx.Response(200, json=envelope(result))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(WaitTimeout):
            with c.streams.lease(12, request_key="job") as lease:
                lease.wait_ready(timeout=0.06)
        assert not lease._thread.is_alive()
    assert calls[-1].endswith("/release")


def test_cleanup_error_does_not_replace_business_exception():
    def handler(request):
        if request.url.path.endswith("/release"):
            return httpx.Response(502, text="upstream failure")
        return httpx.Response(200, json=envelope(claim()))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ValueError, match="worker failed"):
            with c.streams.lease(12, request_key="job") as lease:
                raise ValueError("worker failed")
        assert isinstance(lease.cleanup_error, APIError)
        assert not c._leases
        with pytest.raises(APIError):
            with c.streams.lease(12, request_key="other"):
                pass


def test_invalid_renew_interval_cleans_up_acquired_lease():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        result = claim()
        result["renew_after"] = 0
        return httpx.Response(200, json=envelope(result))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ProtocolError):
            with c.streams.lease(12, request_key="job"):
                pass
    assert calls[-1].endswith("/release")


@pytest.mark.parametrize("terminal", ["completed", "partial", "failed"])
def test_snapshot_wait_preserves_terminal_business_result(terminal):
    replies = [{"state": "waiting_upload", "poll_after": 0.05}, {"state": terminal, "poll_after": None}]
    with AiviClient(
        "https://aivi.example.com",
        "key",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope(replies.pop(0)))),
    ) as c:
        assert c.snapshots.wait(ID, timeout=2)["state"] == terminal
    assert not replies


def test_snapshot_wait_timeout_does_not_create_or_cancel_jobs():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=envelope({"state": "queued", "poll_after": 0.05}))

    with AiviClient("https://aivi.example.com", "key", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(WaitTimeout):
            c.snapshots.wait(ID, timeout=0.06)
    assert calls and all(request.method == "GET" for request in calls)
