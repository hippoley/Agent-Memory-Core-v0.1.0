"""Transport failure boundaries shared by chat and embedding adapters."""
import http.client
import threading
import urllib.request

import pytest

from agent_memory_core.openai_compat import (
    OpenAICompatEmbedder,
    OpenAICompatFactExtractor,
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
