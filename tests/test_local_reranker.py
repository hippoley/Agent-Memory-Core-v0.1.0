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


@pytest.mark.parametrize("query,documents", [
    ("q" * 2001, ["doc"]),
    ("query", ["x" * 24001]),
    ("query", ["x"] * 31),
])
def test_oversized_inputs_are_rejected_before_inference(monkeypatch, query, documents):
    monkeypatch.setattr(reranker, "_rank", lambda *args: pytest.fail("model called"))
    with pytest.raises(ValueError):
        reranker.rank(query, documents)
