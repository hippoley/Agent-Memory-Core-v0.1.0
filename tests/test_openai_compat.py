"""Transport failure boundaries shared by chat and embedding adapters."""
import http.client
import io
import json
import threading
import urllib.error
import urllib.request

import pytest

from agent_memory_core.openai_compat import (
    OpenAICompatEmbedder,
    OpenAICompatFactExtractor,
)
from agent_memory_core.model_admission import (
    AdmissionDeferred,
    ModelAdmissionBackendStatusUnavailable,
    ModelAdmissionBusy,
    ModelAdmissionMemoryPressure,
    ModelAdmissionStateUnavailable,
    ModelAdmissionUncertain,
)


def _client_with_broken_response(monkeypatch, kind, error):
    state = {"opened": 0, "closed": False}

    class BrokenResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            state["closed"] = True

        def read(self, _limit):
            raise error

    class FakeOpener:
        def open(self, _request, timeout):
            state["opened"] += 1
            return BrokenResponse()

    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *_args: FakeOpener())
    slot = threading.BoundedSemaphore(1) if kind == "extractor" else None
    if kind == "extractor":
        client = OpenAICompatFactExtractor(
            model="local-chat", admission_slot=slot,
            base_url="http://127.0.0.1:11435/v1/chat/completions")
        call = lambda: client("Remember this preference")
    else:
        client = OpenAICompatEmbedder(
            model="local-embedding",
            base_url="http://127.0.0.1:11435/v1/embeddings")
        call = lambda: client.embed(["Remember this preference"])
    return call, slot, state


@pytest.mark.parametrize("kind", ["extractor", "embedder"])
def test_truncated_response_is_unavailable_and_releases_resources(monkeypatch, kind):
    failure = http.client.IncompleteRead(b'{"partial":', 100)
    call, slot, state = _client_with_broken_response(monkeypatch, kind, failure)
    with pytest.raises(RuntimeError, match="endpoint unavailable") as caught:
        call()
    assert caught.value.__cause__ is failure
    # A transport failure must not trigger the extractor's schema retry.
    assert state == {"opened": 1, "closed": True}
    if slot is not None:
        assert slot.acquire(blocking=False)
        slot.release()


@pytest.mark.parametrize("kind", ["extractor", "embedder"])
@pytest.mark.parametrize("failure", [TypeError("transport implementation bug"),
                                     KeyboardInterrupt()])
def test_unexpected_error_propagates_and_releases_resources(monkeypatch, kind, failure):
    call, slot, state = _client_with_broken_response(monkeypatch, kind, failure)
    with pytest.raises(type(failure)) as caught:
        call()
    assert caught.value is failure
    assert state == {"opened": 1, "closed": True}
    if slot is not None:
        assert slot.acquire(blocking=False)
        slot.release()


def _client_with_http_error(monkeypatch, kind, status, body):
    class FakeOpener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(
                request.full_url, status, "gateway rejected", {}, io.BytesIO(body))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: FakeOpener())
    if kind == "extractor":
        client = OpenAICompatFactExtractor(
            model="local-chat", base_url="http://127.0.0.1:11436/v1/chat/completions")
        return lambda: client("Remember this preference")
    client = OpenAICompatEmbedder(
        model="local-embedding", dimensions=384,
        base_url="http://127.0.0.1:11436/v1/embeddings")
    return lambda: client.embed(["Remember this preference"])


@pytest.mark.parametrize("kind", ["extractor", "embedder"])
@pytest.mark.parametrize("status,code,expected,retry_after", [
    (429, "admission_busy", ModelAdmissionBusy, 2.0),
    (503, "admission_memory_pressure", ModelAdmissionMemoryPressure, 30.0),
    (503, "admission_uncertain", ModelAdmissionUncertain, 30.0),
    (503, "admission_backend_status_unavailable",
     ModelAdmissionBackendStatusUnavailable, 30.0),
    (503, "admission_state_unavailable",
     ModelAdmissionStateUnavailable, 30.0),
])
def test_known_gateway_rejection_has_bounded_defer_semantics(
        monkeypatch, kind, status, code, expected, retry_after):
    call = _client_with_http_error(
        monkeypatch, kind, status,
        json.dumps({"error": {"code": code, "message": "not exposed"}}).encode())
    with pytest.raises(expected) as caught:
        call()
    assert caught.value.code == code
    assert caught.value.retry_after == retry_after
    assert "not exposed" not in str(caught.value)


@pytest.mark.parametrize("status,body", [
    (503, b'{"error":{"code":"admission_busy"}}'),  # wrong status for code
    (503, b'{"error":{"code":"some_other_503"}}'),
    (503, b'{"error":{"code":[]}}'),
    (503, b'x' * 4097),
])
def test_untrusted_http_error_keeps_ordinary_transport_failure(monkeypatch, status, body):
    call = _client_with_http_error(monkeypatch, "embedder", status, body)
    with pytest.raises(RuntimeError, match="Embedding endpoint unavailable") as caught:
        call()
    assert not isinstance(caught.value, AdmissionDeferred)


@pytest.mark.parametrize("body", [
    b'{"choices":[{"message":{"content":null}}]}',
    b'{"choices":[{"message":null}]}',
    b'{"choices":{}}',
    b'[]',
])
def test_extractor_rejects_wrong_response_types_as_invalid_contract(monkeypatch, body):
    state = {"opened": 0}

    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, _limit):
            return body

    class FakeOpener:
        def open(self, _request, timeout):
            state["opened"] += 1
            return Response()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: FakeOpener())
    client = OpenAICompatFactExtractor(
        model="local-chat", base_url="http://127.0.0.1:11436/v1/chat/completions")
    with pytest.raises(RuntimeError, match="invalid JSON contract"):
        client("Remember this preference")
    assert state["opened"] == 1
