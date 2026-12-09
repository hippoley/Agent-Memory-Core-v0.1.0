import asyncio

import pytest

from agent_memory_core import temporal_dispatcher as dispatcher


def test_outages_back_off_then_recover(monkeypatch):
    calls = []
    delays = []

    async def run(**kwargs):
        calls.append(kwargs)
        if len(calls) <= 7:
            raise OSError("dependency offline")

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(dispatcher, "_run_dispatcher", run)
    monkeypatch.setattr(dispatcher.asyncio, "sleep", sleep)
    asyncio.run(dispatcher.run_dispatcher())
    assert delays == [1, 2, 4, 8, 16, 30, 30]
    assert len(calls) == 8


@pytest.mark.parametrize("once,error", [(True, OSError), (False, ValueError)])
def test_once_and_programming_errors_are_not_hidden(monkeypatch, once, error):
    async def run(**kwargs):
        raise error("failure")

    monkeypatch.setattr(dispatcher, "_run_dispatcher", run)
    with pytest.raises(error):
        asyncio.run(dispatcher.run_dispatcher(once=once))
