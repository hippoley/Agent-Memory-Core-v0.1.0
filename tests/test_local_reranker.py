import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_memory_core import local_reranker as reranker


def test_busy_request_does_not_enter_model_and_slot_recovers(monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    def model(*args):
        entered.set()
        assert release.wait(3)
        raise ValueError("invalid model response")

    monkeypatch.setattr(reranker, "_rank", model)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(reranker.rank, "query", ["document"])
        assert entered.wait(3)
        try:
            with pytest.raises(RuntimeError, match="busy"):
                reranker.rank("query", ["other"])
        finally:
            release.set()
        with pytest.raises(ValueError):
            first.result()
    monkeypatch.setattr(reranker, "_rank", lambda *args: [0])
    assert reranker.rank("query", ["document"]) == [0]


def test_extractor_and_reranker_share_one_local_model_slot():
    from agent_memory_core.local_model_admission import LOCAL_MODEL_SLOT
    from agent_memory_core.openai_compat import OpenAICompatFactExtractor

    extractor = OpenAICompatFactExtractor(
        model="qwen3.5:35b",
        base_url="http://127.0.0.1:11435/v1/chat/completions",
        admission_slot=LOCAL_MODEL_SLOT,
    )
    assert LOCAL_MODEL_SLOT.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="Local model busy"):
            extractor("remember this")
        with pytest.raises(RuntimeError, match="busy"):
            reranker.rank("query", ["document"])
    finally:
        LOCAL_MODEL_SLOT.release()


@pytest.mark.parametrize("query,documents", [
    ("q" * 2001, ["doc"]),
    ("query", ["x" * 24001]),
    ("query", ["x"] * 31),
])
def test_oversized_inputs_are_rejected_before_inference(monkeypatch, query, documents):
    monkeypatch.setattr(reranker, "_rank", lambda *args: pytest.fail("model called"))
    with pytest.raises(reranker.RerankerUnavailable):
        reranker.rank(query, documents)


@pytest.mark.parametrize("content", ["```", "```json{\"order\":[0]}", "[]", "{}"])
def test_malformed_model_output_releases_slot_and_reports_unavailable(monkeypatch, content):
    import io
    import json

    def response(*_args, **_kwargs):
        return io.BytesIO(json.dumps({
            "choices": [{"message": {"content": content}}],
        }).encode())

    monkeypatch.setattr(reranker.urllib.request, "urlopen", response)
    with pytest.raises(reranker.RerankerUnavailable, match="Malformed"):
        reranker.rank("query", ["document"])
    assert reranker._SLOT.acquire(blocking=False)
    reranker._SLOT.release()


def test_truncated_http_response_is_unavailable_and_releases_slot(monkeypatch):
    import http.client
    import io

    class TruncatedResponse(io.BytesIO):
        def read(self, *_args):
            raise http.client.IncompleteRead(b'{"choices":', 50)

    monkeypatch.setattr(reranker.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: TruncatedResponse())
    with pytest.raises(reranker.RerankerUnavailable, match="Malformed"):
        reranker.rank("query", ["document"])
    assert reranker._SLOT.acquire(blocking=False)
    reranker._SLOT.release()
