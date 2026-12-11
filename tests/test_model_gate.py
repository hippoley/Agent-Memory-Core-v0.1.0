"""Local fault injection for the fail-closed shared model admission gate."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from agent_memory_core import model_gate


class BackendState:
    def __init__(self, *, body=b'{"ok":true}', status=200, framing="length",
                 block=False, ps_body=b'{"models":[]}', content_encoding=None):
        self.body = body
        self.status = status
        self.framing = framing
        self.block = block
        self.ps_body = ps_body
        self.content_encoding = content_encoding
        self.accept_encoding = None
        self.entered = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()
        self.lock = threading.Lock()
        self.started = 0
        self.active = 0
        self.peak = 0

    def begin(self):
        with self.lock:
            self.started += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        self.entered.set()

    def finish(self):
        with self.lock:
            self.active -= 1
        self.completed.set()


def backend_handler(state):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path == "/api/version":
                body = b'{"version":"test"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path != "/api/ps":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(state.ps_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(state.ps_body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            state.begin()
            state.accept_encoding = self.headers.get("Accept-Encoding")
            try:
                if state.block:
                    assert state.release.wait(3), "test backend was not released"
                self.send_response(state.status)
                self.send_header("Content-Type", "application/json")
                if state.content_encoding:
                    self.send_header("Content-Encoding", state.content_encoding)
                if state.framing == "length":
                    self.send_header("Content-Length", str(len(state.body)))
                elif state.framing == "truncated-length":
                    self.send_header("Content-Length", str(len(state.body) + 10))
                elif state.framing in ("chunked", "truncated-chunked"):
                    self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                if state.framing in ("chunked", "truncated-chunked"):
                    self.wfile.write(f"{len(state.body):x}\r\n".encode())
                    self.wfile.write(state.body + b"\r\n")
                    if state.framing == "chunked":
                        self.wfile.write(b"0\r\n\r\n")
                else:
                    self.wfile.write(state.body)
                self.wfile.flush()
                self.close_connection = True
            finally:
                state.finish()

    return Handler


@contextmanager
def running_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@contextmanager
def running_gate(tmp_path, backend, **overrides):
    defaults = dict(
        host="127.0.0.1", port=0,
        backend_url=f"http://127.0.0.1:{backend.server_address[1]}",
        state_path=tmp_path / "inflight.json",
        client_timeout=1.0, upstream_timeout=2.0,
    )
    defaults.update(overrides)
    config = model_gate.GatewayConfig(**defaults)
    gate = model_gate.build_server(config)
    thread = threading.Thread(
        target=lambda: gate.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield gate, f"http://127.0.0.1:{gate.server_address[1]}"
    finally:
        gate.shutdown()
        gate.server_close()
        thread.join(timeout=2)


def post_json(base, payload=None, *, timeout=2):
    body = json.dumps(payload or {"model": "small", "stream": False}).encode()
    request = urllib.request.Request(
        base + "/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read(), dict(response.headers)


def error_json(call):
    with pytest.raises(urllib.error.HTTPError) as caught:
        call()
    with caught.value as error:
        return error.code, json.load(error), dict(error.headers)


def raw_post_response(port, payload=None):
    body = json.dumps(payload or {"model": "small", "stream": False}).encode()
    request = (
        b"POST /v1/chat/completions HTTP/1.1\r\nHost: local\r\n"
        b"Content-Type: application/json\r\nConnection: close\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    client = socket.create_connection(("127.0.0.1", port), timeout=1)
    try:
        # A single write puts the complete request in the kernel before a
        # thread-limit rejection closes the connection.
        client.sendall(request)
        response = b""
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            response += chunk
        return response
    finally:
        client.close()


def wait_until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    pytest.fail("condition did not become true")


def test_success_proxies_complete_response_and_clears_marker(tmp_path):
    backend = BackendState(body=b'{"result":"complete"}')
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream) as (gate, base):
            status, body, _ = post_json(base)
            assert status == 200 and json.loads(body) == {"result": "complete"}
            assert backend.started == 1 and backend.peak == 1
            assert gate.gate_state.snapshot() == {
                "active": False, "uncertain": False, "busy": 0}
            assert not (tmp_path / "inflight.json").exists()


def test_two_gate_instances_cannot_overwrite_the_same_inflight_marker(tmp_path):
    marker = tmp_path / "inflight.json"
    first = model_gate.GateState(marker)
    second = model_gate.GateState(marker)
    assert first.try_begin() is True
    with pytest.raises(model_gate.GateError) as caught:
        second.try_begin()
    assert caught.value.code == "admission_uncertain"
    assert marker.exists()
    assert second.snapshot()["uncertain"] is True
    first.finish()


def test_marker_cleanup_failure_switches_state_to_uncertain_before_returning(
        tmp_path, monkeypatch):
    state = model_gate.GateState(tmp_path / "inflight.json")
    assert state.try_begin()
    monkeypatch.setattr(
        state, "_remove_marker",
        lambda: (_ for _ in ()).throw(OSError("simulated directory fsync failure")),
    )
    with pytest.raises(OSError):
        state.finish()
    assert state.snapshot() == {"active": False, "uncertain": True, "busy": 0}


def test_backend_url_rejects_path_prefixes(tmp_path):
    with pytest.raises(ValueError, match="path prefix"):
        model_gate.GatewayConfig(
            backend_url="http://127.0.0.1:11435/relay",
            state_path=tmp_path / "inflight.json",
        )


def test_operator_reconciliation_requires_confirmation_and_live_backend(tmp_path):
    backend = BackendState()
    with running_server(backend_handler(backend)) as upstream:
        config = model_gate.GatewayConfig(
            backend_url=f"http://127.0.0.1:{upstream.server_address[1]}",
            state_path=tmp_path / "inflight.json",
        )
        state = model_gate.GateState(config)
        assert state.try_begin() and config.state_path.exists()
        with pytest.raises(ValueError, match="confirmation"):
            model_gate.reconcile_after_backend_restart(
                config, gate_stopped_and_backend_restarted=False)
        assert config.state_path.exists()
        assert model_gate.reconcile_after_backend_restart(
            config, gate_stopped_and_backend_restarted=True)
        assert not config.state_path.exists()


def test_second_model_request_is_busy_and_never_reaches_backend(tmp_path):
    backend = BackendState(block=True)
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream, max_threads=8) as (gate, base):
            first = {}
            thread = threading.Thread(
                target=lambda: first.setdefault("response", post_json(base)), daemon=True)
            thread.start()
            assert backend.entered.wait(1)
            status, body, headers = error_json(lambda: post_json(base))
            assert status == 429
            assert body["error"]["code"] == "admission_busy"
            assert headers["Retry-After"] == "2"
            assert backend.started == 1
            backend.release.set()
            thread.join(timeout=2)
            assert not thread.is_alive() and first["response"][0] == 200
            assert gate.gate_state.snapshot()["busy"] == 1


def test_client_disconnect_does_not_release_gate_before_backend_drains(tmp_path):
    backend = BackendState(block=True)
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream, max_threads=8) as (gate, base):
            host, port = "127.0.0.1", gate.server_address[1]
            body = b'{"model":"small","stream":false}'
            client = socket.create_connection((host, port), timeout=1)
            client.sendall(
                b"POST /v1/chat/completions HTTP/1.1\r\nHost: local\r\n"
                b"Content-Type: application/json\r\nConnection: close\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            client.close()
            assert backend.entered.wait(1)
            status, payload, _ = error_json(lambda: post_json(base))
            assert status == 429 and payload["error"]["code"] == "admission_busy"
            assert backend.started == 1 and backend.peak == 1
            backend.release.set()
            assert backend.completed.wait(1)
            wait_until(lambda: gate.gate_state.snapshot()["active"] is False)
            assert post_json(base)[0] == 200
            assert backend.started == 2 and backend.peak == 1
            assert not (tmp_path / "inflight.json").exists()


@pytest.mark.parametrize("framing", ["truncated-length", "truncated-chunked"])
def test_incomplete_upstream_response_persists_uncertain_state(
        tmp_path, framing):
    backend = BackendState(body=b'{"partial":true}', framing=framing)
    marker = tmp_path / "inflight.json"
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream) as (gate, base):
            status, body, _ = error_json(lambda: post_json(base))
            assert status == 503 and body["error"]["code"] == "admission_uncertain"
            assert marker.exists()
            assert gate.gate_state.snapshot()["uncertain"] is True

        # A process restart must fail closed instead of treating lock release
        # as proof that the upstream computation ended.
        with running_gate(tmp_path, upstream) as (_restarted, base):
            status, ready, _ = error_json(
                lambda: urllib.request.urlopen(base + "/readyz", timeout=1))
            assert status == 503 and ready["uncertain"] is True
            assert urllib.request.urlopen(base + "/healthz", timeout=1).status == 200
            before = backend.started
            status, body, _ = error_json(lambda: post_json(base))
            assert status == 503 and body["error"]["code"] == "admission_uncertain"
            assert backend.started == before


def test_complete_chunked_response_exactly_at_limit_is_accepted(tmp_path):
    body = b"x" * 64
    backend = BackendState(body=body, framing="chunked")
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream, response_limit=len(body)) as (gate, base):
            assert post_json(base)[1] == body
            assert gate.gate_state.snapshot()["uncertain"] is False
            assert not (tmp_path / "inflight.json").exists()


def test_gate_requests_identity_encoding_and_rejects_encoded_bytes_after_drain(
        tmp_path):
    backend = BackendState(body=b"not-plain-json", content_encoding="gzip")
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream) as (gate, base):
            status, body, _ = error_json(lambda: post_json(base))
            assert status == 502
            assert body["error"]["code"] == "unsupported_upstream_encoding"
            assert backend.accept_encoding == "identity"
            assert gate.gate_state.snapshot()["uncertain"] is False
            assert not (tmp_path / "inflight.json").exists()


def _resource_config(tmp_path, upstream, *, mem_kb=1000, total=1000,
                     used=200, reserve=100, sizes=None):
    meminfo = tmp_path / "meminfo"
    vram_total = tmp_path / "vram_total"
    vram_used = tmp_path / "vram_used"
    meminfo.write_text(f"MemAvailable: {mem_kb} kB\n", encoding="ascii")
    vram_total.write_text(str(total), encoding="ascii")
    vram_used.write_text(str(used), encoding="ascii")
    return model_gate.GatewayConfig(
        host="127.0.0.1", port=0,
        backend_url=f"http://127.0.0.1:{upstream.server_address[1]}",
        state_path=tmp_path / "state", min_available_bytes=512_000,
        meminfo_path=meminfo, vram_total_path=vram_total,
        vram_used_path=vram_used, vram_reserve_bytes=reserve,
        model_sizes=sizes or {"cold": 600})


def test_resource_guard_separates_host_reserve_and_cold_model_vram(tmp_path):
    backend = BackendState(ps_body=b'{"models":[]}')
    with running_server(backend_handler(backend)) as upstream:
        config = _resource_config(tmp_path, upstream)
        model_gate._check_resources(config, {"model": "cold"})
        config.vram_used_path.write_text("400", encoding="ascii")
        with pytest.raises(model_gate.GateError) as caught:
            model_gate._check_resources(config, {"model": "cold"})
        assert caught.value.code == "admission_memory_pressure"


def test_loaded_model_only_requires_accelerator_reserve(tmp_path):
    backend = BackendState(ps_body=b'{"models":[{"model":"cold"}]}')
    with running_server(backend_handler(backend)) as upstream:
        config = _resource_config(tmp_path, upstream, used=850, reserve=100,
                                  sizes={"cold": 600})
        model_gate._check_resources(config, {"model": "cold"})


@pytest.mark.parametrize("case,expected", [
    ("host", "admission_memory_pressure"),
    ("unknown", "admission_model_unbudgeted"),
    ("counter", "admission_backend_status_unavailable"),
    ("backend", "admission_backend_status_unavailable"),
])
def test_resource_guard_fails_closed_with_stable_code(tmp_path, case, expected):
    ps_body = b'{"not_models":[]}' if case == "backend" else b'{"models":[]}'
    backend = BackendState(ps_body=ps_body)
    with running_server(backend_handler(backend)) as upstream:
        config = _resource_config(
            tmp_path, upstream, mem_kb=100 if case == "host" else 1000)
        payload = {"model": "unknown" if case == "unknown" else "cold"}
        if case == "counter":
            config.vram_used_path.write_text("not-an-integer", encoding="ascii")
        with pytest.raises(model_gate.GateError) as caught:
            model_gate._check_resources(config, payload)
        assert caught.value.code == expected


def test_thread_limit_rejects_excess_request_before_backend(tmp_path):
    backend = BackendState(block=True)
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream, max_threads=1) as (gate, base):
            first = threading.Thread(target=lambda: post_json(base), daemon=True)
            first.start()
            assert backend.entered.wait(1)
            response = raw_post_response(gate.server_address[1])
            headers, raw_body = response.split(b"\r\n\r\n", 1)
            assert b" 429 " in headers
            assert json.loads(raw_body)["error"]["code"] == "admission_busy"
            assert gate.gate_state.snapshot()["busy"] == 1
            assert backend.started == 1
            backend.release.set()
            first.join(timeout=2)
            assert not first.is_alive()


@pytest.mark.parametrize("payload,limit,expected", [
    ({"model": "small", "stream": True}, 1024, (400, "streaming_not_supported")),
    ({"model": "small", "padding": "x" * 100}, 32, (413, "request_too_large")),
])
def test_rejected_request_never_creates_marker_or_reaches_backend(
        tmp_path, payload, limit, expected):
    backend = BackendState()
    with running_server(backend_handler(backend)) as upstream:
        with running_gate(tmp_path, upstream, request_limit=limit) as (gate, base):
            status, body, _ = error_json(lambda: post_json(base, payload))
            assert (status, body["error"]["code"]) == expected
            assert backend.started == 0
            assert gate.gate_state.snapshot()["active"] is False
            assert not (tmp_path / "inflight.json").exists()
