"""Fail-closed HTTP admission gate for AMC's shared local model backend.

The gate serializes chat and embedding requests.  It deliberately buffers a
complete upstream response before replying, so a client disconnect never makes
the state of an in-flight model request ambiguous.  A durable marker survives a
process crash; operators must reconcile and remove it explicitly before the
gate accepts more model work.

Host ``MemAvailable`` is only compared with the configured host reserve.  When
paired accelerator total/used counter paths are configured, cold model weight
plus the accelerator reserve is compared with accelerator free bytes.  Without
those counter paths no model weight is charged to host RAM, because those byte
pools are not comparable on discrete-accelerator hosts.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit


REQUEST_LIMIT = 1024 * 1024
RESPONSE_LIMIT = 8 * 1024 * 1024
STATUS_LIMIT = 1024 * 1024
ALLOWED_PATHS = frozenset(("/v1/chat/completions", "/v1/embeddings"))
BUSY_MESSAGE = "Another local model request is already in progress."
UNCERTAIN_MESSAGE = "A previous local model request has uncertain completion state."


class GateError(RuntimeError):
    """An expected request rejection with a stable public error code."""

    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class UpstreamUncertain(RuntimeError):
    """The model request may have reached the backend but did not fully drain."""


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _env_float(name: str, default: float, *, minimum: float,
               maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _model_sizes_from_env() -> dict[str, int]:
    raw = os.getenv("MODEL_GATE_MODEL_SIZES_JSON", "{}").strip() or "{}"
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("MODEL_GATE_MODEL_SIZES_JSON must be valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("MODEL_GATE_MODEL_SIZES_JSON must be a JSON object")
    result: dict[str, int] = {}
    for model, size in value.items():
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Model size keys must be nonempty strings")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("Model size values must be positive integer bytes")
        result[model] = size
    return result


@dataclass(frozen=True)
class GatewayConfig:
    """Validated runtime configuration, injectable by unit tests."""

    host: str = "0.0.0.0"
    port: int = 8766
    backend_url: str = "http://host.docker.internal:11435"
    state_path: Path = Path("/app/model-gate-state/inflight.json")
    client_timeout: float = 5.0
    upstream_timeout: float = 60.0
    max_threads: int = 8
    request_limit: int = REQUEST_LIMIT
    response_limit: int = RESPONSE_LIMIT
    min_available_bytes: int = 0
    model_sizes: Mapping[str, int] = field(default_factory=dict)
    meminfo_path: Path = Path("/proc/meminfo")
    vram_total_path: Path | None = None
    vram_used_path: Path | None = None
    vram_reserve_bytes: int = 0

    def __post_init__(self) -> None:
        integer_fields = {
            "port": self.port, "max_threads": self.max_threads,
            "request_limit": self.request_limit, "response_limit": self.response_limit,
            "min_available_bytes": self.min_available_bytes,
            "vram_reserve_bytes": self.vram_reserve_bytes,
        }
        if any(isinstance(value, bool) or not isinstance(value, int)
               for value in integer_fields.values()):
            raise ValueError("port, thread, byte limit and reserve values must be integers")
        if not isinstance(self.host, str) or not isinstance(self.backend_url, str):
            raise ValueError("host and backend_url must be strings")
        for value in (self.client_timeout, self.upstream_timeout):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("timeouts must be numeric")
        parsed = urlsplit(self.backend_url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username or parsed.password or parsed.query
                or parsed.fragment):
            raise ValueError("backend_url must be an http(s) URL without credentials or query")
        if parsed.path not in ("", "/"):
            raise ValueError("backend_url must not contain a path prefix")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("backend_url port is invalid") from exc
        if not 0 <= self.port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if not self.host or not 0 < self.client_timeout <= 60 or not 0 < self.upstream_timeout <= 600:
            raise ValueError("host and positive timeouts are required")
        if not 1 <= self.max_threads <= 8:
            raise ValueError("max_threads must be between 1 and 8")
        if not 1 <= self.request_limit <= REQUEST_LIMIT:
            raise ValueError("request_limit must be between 1 byte and 1 MiB")
        if not 1 <= self.response_limit <= RESPONSE_LIMIT:
            raise ValueError("response_limit must be between 1 byte and 8 MiB")
        if self.min_available_bytes < 0:
            raise ValueError("min_available_bytes cannot be negative")
        if self.vram_reserve_bytes < 0:
            raise ValueError("vram_reserve_bytes cannot be negative")
        if (self.vram_total_path is None) != (self.vram_used_path is None):
            raise ValueError("vram_total_path and vram_used_path must be configured together")
        if self.vram_total_path is None and self.vram_reserve_bytes:
            raise ValueError("vram_reserve_bytes requires VRAM total and used paths")
        for model, size in self.model_sizes.items():
            if (not isinstance(model, str) or not model.strip()
                    or isinstance(size, bool) or not isinstance(size, int) or size <= 0):
                raise ValueError("model_sizes must map nonempty model ids to positive bytes")
        object.__setattr__(self, "state_path", Path(self.state_path))
        object.__setattr__(self, "meminfo_path", Path(self.meminfo_path))
        if self.state_path.name in ("", ".", ".."):
            raise ValueError("state_path must identify a marker file")
        if self.meminfo_path.name in ("", ".", ".."):
            raise ValueError("meminfo_path must identify a file")
        if self.vram_total_path is not None:
            object.__setattr__(self, "vram_total_path", Path(self.vram_total_path))
            object.__setattr__(self, "vram_used_path", Path(self.vram_used_path))
            if (self.vram_total_path.name in ("", ".", "..")
                    or self.vram_used_path.name in ("", ".", "..")):
                raise ValueError("VRAM counter paths must identify files")
        object.__setattr__(self, "model_sizes", dict(self.model_sizes))

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        return cls(
            host=os.getenv("MODEL_GATE_HOST", "0.0.0.0").strip(),
            port=_env_int("MODEL_GATE_PORT", 8766, minimum=1, maximum=65535),
            backend_url=os.getenv(
                "MODEL_GATE_BACKEND_URL", "http://host.docker.internal:11435").rstrip("/"),
            state_path=Path(os.getenv(
                "MODEL_GATE_STATE_PATH", "/app/model-gate-state/inflight.json")),
            client_timeout=_env_float(
                "MODEL_GATE_CLIENT_TIMEOUT_SECONDS", 5.0, minimum=0.1, maximum=60.0),
            upstream_timeout=_env_float(
                "MODEL_GATE_UPSTREAM_TIMEOUT_SECONDS", 60.0, minimum=1.0, maximum=600.0),
            max_threads=_env_int("MODEL_GATE_MAX_THREADS", 8, minimum=1, maximum=8),
            min_available_bytes=_env_int(
                "MODEL_GATE_MIN_AVAILABLE_BYTES", 0, minimum=0,
                maximum=2**63 - 1),
            model_sizes=_model_sizes_from_env(),
            meminfo_path=Path(os.getenv("MODEL_GATE_MEMINFO_PATH", "/proc/meminfo")),
            vram_total_path=_optional_env_path("MODEL_GATE_VRAM_TOTAL_PATH"),
            vram_used_path=_optional_env_path("MODEL_GATE_VRAM_USED_PATH"),
            vram_reserve_bytes=_env_int(
                "MODEL_GATE_VRAM_RESERVE_BYTES", 0, minimum=0,
                maximum=2**63 - 1),
        )

    @property
    def backend(self):
        return urlsplit(self.backend_url)


class GateState:
    """Process state plus a crash-durable in-flight marker."""

    def __init__(self, marker_path: str | Path | GatewayConfig):
        if isinstance(marker_path, GatewayConfig):
            marker_path = marker_path.state_path
        self.marker_path = Path(marker_path)
        self._lock = threading.Lock()
        self._active = False
        self._uncertain = self.marker_path.exists()
        self._busy_count = 0

    def snapshot(self) -> dict[str, bool | int]:
        with self._lock:
            return {
                "active": self._active,
                "uncertain": self._uncertain,
                "busy": self._busy_count,
            }

    def try_begin(self) -> bool:
        """Atomically reserve the gate and persist the marker before HTTP."""
        with self._lock:
            if self._uncertain:
                raise GateError("admission_uncertain", UNCERTAIN_MESSAGE)
            if self._active:
                self._busy_count += 1
                return False
            try:
                self._write_marker()
            except FileExistsError as exc:
                # Another gate process acquired the shared marker after this
                # process started. Multiple instances are a deployment error;
                # fail closed instead of replacing its ownership record.
                self._uncertain = True
                raise GateError("admission_uncertain", UNCERTAIN_MESSAGE) from exc
            except OSError:
                # Creation may have succeeded before file or directory fsync
                # failed. Treat a visible marker as uncertain immediately.
                self._uncertain = self.marker_path.exists()
                raise
            self._active = True
            return True

    # A short alias is convenient in tests and embedding applications.
    begin = try_begin

    def record_busy(self) -> None:
        with self._lock:
            self._busy_count += 1

    def finish(self) -> None:
        """Clear a fully drained request and durably remove its marker."""
        with self._lock:
            if not self._active:
                return
            try:
                self._remove_marker()
            except OSError:
                # Make the in-memory state fail closed before releasing the
                # lock. Best-effort marker recreation covers unlink followed
                # by directory-fsync failure; the original error still tells
                # the handler to return a stable unavailable response.
                self._active = False
                self._uncertain = True
                if not self.marker_path.exists():
                    try:
                        self._write_marker()
                    except OSError:
                        pass
                raise
            else:
                self._active = False

    def mark_uncertain(self) -> None:
        """Keep the marker and reject all future inference until reconciled."""
        with self._lock:
            self._uncertain = True
            self._active = False
            if not self.marker_path.exists():
                self._write_marker()

    def _write_marker(self) -> None:
        directory = self.marker_path.parent
        directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": 1, "inflight": True,
                              "started_unix": int(time.time())},
                             separators=(",", ":")).encode()
        descriptor = os.open(
            self.marker_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            _fsync_directory(directory)
        except Exception:
            # Never remove a possibly durable ownership marker on an unknown
            # write/fsync outcome. Its presence is the fail-closed signal.
            raise

    def _remove_marker(self) -> None:
        try:
            self.marker_path.unlink()
        except FileNotFoundError:
            pass
        _fsync_directory(self.marker_path.parent)


def _fsync_directory(directory: Path) -> None:
    # Windows cannot open directories with os.open.  Production is Linux; the
    # file itself is still fsynced on Windows developer/test hosts.
    if os.name == "nt":
        return
    descriptor = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _mem_available(path: Path) -> int:
    try:
        with path.open(encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    fields = line.split()
                    if len(fields) != 3 or fields[2] != "kB":
                        break
                    return int(fields[1]) * 1024
    except (OSError, UnicodeError, ValueError) as exc:
        raise GateError("admission_backend_status_unavailable",
                        "Resource status is unavailable.") from exc
    raise GateError("admission_backend_status_unavailable",
                    "Resource status is unavailable.")


def _optional_env_path(name: str) -> Path | None:
    value = os.getenv(name)
    return Path(value.strip()) if value is not None and value.strip() else None


def _byte_counter(path: Path) -> int:
    try:
        raw = path.read_text(encoding="ascii").strip()
        value = int(raw)
    except (OSError, UnicodeError, ValueError) as exc:
        raise GateError("admission_backend_status_unavailable",
                        "Accelerator resource status is unavailable.") from exc
    if value < 0:
        raise GateError("admission_backend_status_unavailable",
                        "Accelerator resource status is unavailable.")
    return value


def _connection(config: GatewayConfig):
    parsed = config.backend
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    kind = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    return kind(parsed.hostname, port, timeout=config.upstream_timeout)


def _backend_path(config: GatewayConfig, path: str) -> str:
    prefix = config.backend.path.rstrip("/")
    return prefix + path


def _read_complete(response: http.client.HTTPResponse, limit: int) -> bytes:
    """Read framed or EOF-delimited HTTP and reject truncation/oversize."""
    lengths = response.headers.get_all("Content-Length", [])
    expected = None
    if lengths:
        normalized = {value.strip() for item in lengths for value in item.split(",")}
        if len(normalized) != 1:
            raise UpstreamUncertain("conflicting content length")
        try:
            expected = int(next(iter(normalized)))
        except ValueError as exc:
            raise UpstreamUncertain("invalid content length") from exc
        if expected < 0 or expected > limit:
            raise UpstreamUncertain("upstream response too large")
    transfers = response.headers.get_all("Transfer-Encoding", [])
    transfer_tokens = [token.strip().lower()
                       for value in transfers for token in value.split(",")]
    if transfer_tokens and transfer_tokens != ["chunked"]:
        raise UpstreamUncertain("unsupported transfer encoding")
    if transfer_tokens and expected is not None:
        raise UpstreamUncertain("ambiguous response framing")
    try:
        body = response.read(limit + 1)
    except (OSError, http.client.HTTPException, socket.timeout) as exc:
        raise UpstreamUncertain("upstream response incomplete") from exc
    if len(body) > limit or (expected is not None and len(body) != expected):
        raise UpstreamUncertain("upstream response incomplete or too large")
    if expected is None:
        # A bounded read that returns exactly ``limit`` bytes does not itself
        # prove EOF or a terminal chunk.  Probe once more and require the
        # HTTPResponse parser to report closed framing before declaring the
        # response fully drained.
        try:
            tail = response.read(1)
        except (OSError, http.client.HTTPException, socket.timeout) as exc:
            raise UpstreamUncertain("upstream response incomplete") from exc
        if tail:
            raise UpstreamUncertain("upstream response too large")
        isclosed = getattr(response, "isclosed", None)
        if callable(isclosed) and not isclosed():
            raise UpstreamUncertain("upstream response framing did not terminate")
    return body


def _loaded_models(config: GatewayConfig) -> set[str]:
    connection = _connection(config)
    try:
        connection.request("GET", _backend_path(config, "/api/ps"),
                           headers={"Connection": "close", "Accept": "application/json"})
        response = connection.getresponse()
        body = _read_complete(response, STATUS_LIMIT)
        if response.status != 200:
            raise GateError("admission_backend_status_unavailable",
                            "Model backend status is unavailable.")
        data = json.loads(body)
        models = data["models"]
        if not isinstance(models, list):
            raise TypeError("models is not a list")
        loaded = set()
        for item in models:
            if not isinstance(item, dict):
                raise TypeError("model entry is not an object")
            name = item.get("model") or item.get("name")
            if not isinstance(name, str) or not name:
                raise TypeError("model name is missing")
            loaded.add(name)
        return loaded
    except GateError:
        raise
    except (OSError, http.client.HTTPException, socket.timeout,
            UpstreamUncertain, ValueError, KeyError, TypeError) as exc:
        raise GateError("admission_backend_status_unavailable",
                        "Model backend status is unavailable.") from exc
    finally:
        connection.close()


def _check_resources(config: GatewayConfig, payload: dict[str, Any]) -> None:
    vram_enabled = config.vram_total_path is not None
    if config.min_available_bytes == 0 and not vram_enabled:
        return
    # Host RAM and accelerator VRAM are independent pools.  Host reserve never
    # includes model weight: doing so incorrectly compares VRAM bytes with
    # MemAvailable on a discrete accelerator host.
    if (config.min_available_bytes
            and _mem_available(config.meminfo_path) < config.min_available_bytes):
        raise GateError("admission_memory_pressure",
                        "Available memory is below the configured model budget.")
    if not vram_enabled:
        return

    model = payload.get("model")
    if not isinstance(model, str) or not model:
        raise GateError("admission_model_unbudgeted",
                        "The requested model has no resource budget.")
    loaded = _loaded_models(config)
    required = config.vram_reserve_bytes
    if model not in loaded:
        estimated = config.model_sizes.get(model)
        if estimated is None:
            raise GateError("admission_model_unbudgeted",
                            "The requested model has no resource budget.")
        required += estimated
    total = _byte_counter(config.vram_total_path)
    used = _byte_counter(config.vram_used_path)
    if total == 0 or used > total:
        raise GateError("admission_backend_status_unavailable",
                        "Accelerator resource status is unavailable.")
    if total - used < required:
        raise GateError("admission_memory_pressure",
                        "Available accelerator memory is below the configured model budget.")


def _proxy(config: GatewayConfig, path: str, body: bytes,
           authorization: str | None) -> tuple[int, str, bytes]:
    connection = _connection(config)
    headers = {"Content-Type": "application/json", "Content-Length": str(len(body)),
               "Accept": "application/json", "Accept-Encoding": "identity",
               "Connection": "close"}
    if authorization:
        headers["Authorization"] = authorization
    try:
        connection.request("POST", _backend_path(config, path), body=body, headers=headers)
        response = connection.getresponse()
        response_body = _read_complete(response, config.response_limit)
        content_encoding = response.headers.get("Content-Encoding", "").strip().lower()
        if content_encoding not in ("", "identity"):
            # The response was completely drained, so the gate can safely
            # release admission. Reject an encoding AMC clients did not ask
            # for instead of mislabelling compressed bytes as JSON.
            rejected = json.dumps({
                "error": {
                    "code": "unsupported_upstream_encoding",
                    "message": "The model backend returned an unsupported encoding.",
                }
            }, separators=(",", ":")).encode()
            return 502, "application/json", rejected
        content_type = _safe_content_type(
            response.headers.get("Content-Type", "application/json"))
        return response.status, content_type, response_body
    except (OSError, http.client.HTTPException, socket.timeout,
            UpstreamUncertain) as exc:
        raise UpstreamUncertain("model response state is uncertain") from exc
    finally:
        connection.close()


def _safe_content_type(value: str) -> str:
    if (not isinstance(value, str) or not value or len(value) > 200
            or "\r" in value or "\n" in value):
        return "application/octet-stream"
    parts = [part.strip().lower() for part in value.split(";")]
    if parts[0] != "application/json":
        return "application/octet-stream"
    if any(part not in ("charset=utf-8", 'charset="utf-8"')
           for part in parts[1:] if part):
        return "application/octet-stream"
    return "application/json; charset=utf-8" if len(parts) > 1 else "application/json"


class LimitedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, *, config: GatewayConfig, state: GateState):
        self.gateway_config = config
        self.gate_state = state
        self._thread_slots = threading.BoundedSemaphore(config.max_threads)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._thread_slots.acquire(blocking=False):
            self.gate_state.record_busy()
            body = json.dumps({"error": {"code": "admission_busy",
                                          "message": BUSY_MESSAGE}},
                              separators=(",", ":")).encode()
            response = (b"HTTP/1.1 429 Too Many Requests\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Connection: close\r\nRetry-After: 2\r\nContent-Length: "
                        + str(len(body)).encode() + b"\r\n\r\n" + body)
            try:
                request.settimeout(self.gateway_config.client_timeout)
                request.sendall(response)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._thread_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._thread_slots.release()


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AMCModelGate/1"
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(self.server.gateway_config.client_timeout)

    def log_message(self, _format, *_args) -> None:
        # Never put request headers, model prompts, or response bodies in logs.
        return

    def do_GET(self) -> None:
        if self.path not in ("/healthz", "/readyz"):
            self._error(404, "not_found", "Not found.")
            return
        snapshot = self.server.gate_state.snapshot()
        status = 503 if self.path == "/readyz" and snapshot["uncertain"] else 200
        self._json(status, snapshot)

    def do_POST(self) -> None:
        if self.path not in ALLOWED_PATHS:
            self._error(404, "not_found", "Not found.")
            return
        payload, body = self._request_json()
        if payload is None:
            return
        if "stream" in payload and payload["stream"] is not False:
            self._error(400, "streaming_not_supported", "Streaming requests are not supported.")
            return
        state = self.server.gate_state
        try:
            acquired = state.try_begin()
        except GateError as exc:
            self._error(exc.status, exc.code, exc.message)
            return
        except OSError:
            self._error(503, "admission_state_unavailable",
                        "Admission state storage is unavailable.")
            return
        if not acquired:
            self._error(429, "admission_busy", BUSY_MESSAGE,
                        extra_headers={"Retry-After": "2"})
            return
        try:
            try:
                _check_resources(self.server.gateway_config, payload)
            except GateError as exc:
                state.finish()
                self._error(exc.status, exc.code, exc.message)
                return
            try:
                status, content_type, response_body = _proxy(
                    self.server.gateway_config, self.path, body,
                    self.headers.get("Authorization"))
            except UpstreamUncertain:
                try:
                    state.mark_uncertain()
                except OSError:
                    pass
                self._error(503, "admission_uncertain", UNCERTAIN_MESSAGE)
                return
            state.finish()
            self._bytes(status, response_body, content_type)
        except OSError:
            # Marker failures and an unclassified post-admission I/O error are
            # fail-closed.  Do not infer that the backend request did not run.
            try:
                state.mark_uncertain()
            except OSError:
                pass
            self._error(503, "admission_uncertain", UNCERTAIN_MESSAGE)
        except Exception:
            # An unexpected post-admission failure must never admit a second
            # model call simply because a handler failed before normal cleanup.
            try:
                state.mark_uncertain()
            except OSError:
                pass
            self._error(503, "admission_uncertain", UNCERTAIN_MESSAGE)

    def _request_json(self):
        if self.headers.get("Transfer-Encoding"):
            self._error(400, "invalid_request", "Chunked request bodies are not accepted.")
            return None, None
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1:
            self._error(411, "content_length_required", "A single Content-Length is required.")
            return None, None
        try:
            length = int(lengths[0])
        except ValueError:
            self._error(400, "invalid_request", "Content-Length is invalid.")
            return None, None
        if length < 0 or length > self.server.gateway_config.request_limit:
            self._error(413, "request_too_large", "Request body exceeds 1 MiB.")
            return None, None
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._error(415, "invalid_content_type", "Content-Type must be application/json.")
            return None, None
        try:
            body = self.rfile.read(length)
        except (OSError, socket.timeout):
            self.close_connection = True
            return None, None
        if len(body) != length:
            self.close_connection = True
            return None, None
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._error(400, "invalid_json", "Request body must be valid JSON.")
            return None, None
        if not isinstance(payload, dict):
            self._error(400, "invalid_json", "Request JSON must be an object.")
            return None, None
        return payload, body

    def _error(self, status: int, code: str, message: str,
               *, extra_headers: Mapping[str, str] | None = None) -> None:
        self._json(status, {"error": {"code": code, "message": message}},
                   extra_headers=extra_headers)

    def _json(self, status: int, value: Any,
              *, extra_headers: Mapping[str, str] | None = None) -> None:
        self._bytes(status, json.dumps(value, separators=(",", ":")).encode(),
                    "application/json", extra_headers=extra_headers)

    def _bytes(self, status: int, body: bytes, content_type: str,
               *, extra_headers: Mapping[str, str] | None = None) -> None:
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            # The upstream response was already drained before this point.
            pass


def build_server(config: GatewayConfig | None = None,
                 state: GateState | None = None) -> LimitedThreadingHTTPServer:
    config = config or GatewayConfig.from_env()
    state = state or GateState(config.state_path)
    return LimitedThreadingHTTPServer(
        (config.host, config.port), GatewayHandler, config=config, state=state)


def reconcile_after_backend_restart(
        config: GatewayConfig, *, gate_stopped_and_backend_restarted: bool) -> bool:
    """Clear a crash marker only after an explicit operator reconciliation.

    The caller must stop every gate/client container and restart the model
    backend first. Backend availability is then checked without sending model
    work. This deliberately cannot run as an automatic timeout recovery.
    """
    if not gate_stopped_and_backend_restarted:
        raise ValueError("Explicit gate-stop and backend-restart confirmation is required")
    connection = _connection(config)
    try:
        connection.request(
            "GET", "/api/version",
            headers={"Accept": "application/json", "Accept-Encoding": "identity",
                     "Connection": "close"},
        )
        response = connection.getresponse()
        body = _read_complete(response, STATUS_LIMIT)
        data = json.loads(body)
        if (response.status != 200 or not isinstance(data, dict)
                or not isinstance(data.get("version"), str)):
            raise GateError("admission_backend_status_unavailable",
                            "Model backend status is unavailable.")
    except GateError:
        raise
    except (OSError, http.client.HTTPException, socket.timeout,
            UpstreamUncertain, ValueError, TypeError) as exc:
        raise GateError("admission_backend_status_unavailable",
                        "Model backend status is unavailable.") from exc
    finally:
        connection.close()
    if not config.state_path.exists():
        return False
    GateState(config)._remove_marker()
    return True


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    config = GatewayConfig.from_env()
    if args:
        if args != ["reconcile", "--confirm-gate-stopped-and-backend-restarted"]:
            raise SystemExit(
                "Usage: python -m agent_memory_core.model_gate "
                "[reconcile --confirm-gate-stopped-and-backend-restarted]")
        removed = reconcile_after_backend_restart(
            config, gate_stopped_and_backend_restarted=True)
        print(json.dumps({"status": "reconciled", "marker_removed": removed},
                         separators=(",", ":")))
        return
    server = build_server(config)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
