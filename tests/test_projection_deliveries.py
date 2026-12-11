"""Integration acceptance for independent, replayable outbox projections."""
import os
from uuid import uuid4
import pytest


@pytest.mark.integration
def test_projection_fanout_isolated_retry_and_dead_letter():
    if not os.getenv("MEMORY_TEST_DSN"):
        pytest.skip("Real PostgreSQL required")
    from agent_memory_core.postgres import PostgresMemory
    from agent_memory_core.projections import ProjectionWorker

    db = PostgresMemory(os.environ["MEMORY_TEST_DSN"])
    try:
        db.migrate()
        tenant = "projection-" + uuid4().hex
        event = uuid4()
        event_type = "memory.projection.test." + uuid4().hex
        with db.conn.transaction():
            db.conn.execute(
                """INSERT INTO memory_outbox
                   (event_id,tenant_id,aggregate_type,aggregate_id,event_type,payload)
                   VALUES (%s,%s,'claim','example',%s,'{}'::jsonb)""",
                (event,tenant,event_type))
        worker = ProjectionWorker(db.conn, max_attempts=2)
        assert worker.enqueue(event_type=event_type,channels=("fts","graph")) == 2
        assert worker.enqueue(event_type=event_type,channels=("fts","graph")) == 0
        # End the setup transaction before the worker owns this connection.
        db.conn.commit()

        def success(conn, tenant_id, event_id, aggregate, kind, payload):
            conn.execute(
                """INSERT INTO memory_events(tenant_id,event_id,event_type,payload)
                   VALUES (%s,%s,'projection.ok','{}'::jsonb)
                   ON CONFLICT(tenant_id,event_id) DO NOTHING""",
                (tenant_id,event_id))

        def failure(conn, tenant_id, event_id, aggregate, kind, payload):
            conn.execute(
                """INSERT INTO memory_events(tenant_id,event_id,event_type,payload)
                   VALUES (%s,%s,'projection.fail','{}'::jsonb)
                   ON CONFLICT(tenant_id,event_id) DO NOTHING""",
                (tenant_id,event_id+"-failed"))
            raise RuntimeError("simulated graph outage")

        assert worker.consume(channel="fts",handler=success,limit=1,filter_event_id=str(event)) == 1
        assert worker.consume(channel="graph",handler=failure,limit=1,filter_event_id=str(event)) == 0
        db.conn.execute(
            """UPDATE memory_projection_deliveries SET available_at=clock_timestamp()
               WHERE event_id=%s AND channel='graph'""",(event,))
        db.conn.commit()
        assert worker.consume(channel="graph",handler=failure,limit=1,filter_event_id=str(event)) == 0
        rows = db.conn.execute(
            """SELECT channel,status,attempts FROM memory_projection_deliveries
               WHERE event_id=%s ORDER BY channel""",(event,)).fetchall()
        assert rows == [("fts","done",1),("graph","dead",2)]
        assert db.conn.execute(
            "SELECT count(*) FROM memory_events WHERE tenant_id=%s",(tenant,)
        ).fetchone()[0] == 1
        db.conn.commit()
        assert worker.requeue_dead(event_id=str(event),channel="graph")
        assert worker.consume(channel="graph",handler=success,limit=1,filter_event_id=str(event)) == 1
        rows = db.conn.execute(
            """SELECT channel,status FROM memory_projection_deliveries
               WHERE event_id=%s ORDER BY channel""",(event,)).fetchall()
        assert rows == [("fts","done"),("graph","done")]
        db.conn.commit()
        assert worker.consume(channel="graph",handler=success,limit=1,filter_event_id=str(event)) == 0
    finally:
        db.close()


def test_projection_worker_validates_configuration():
    from agent_memory_core.projections import ProjectionWorker
    with pytest.raises(ValueError):
        ProjectionWorker(None,max_attempts=0)
    worker=ProjectionWorker(None)
    with pytest.raises(ValueError):
        worker.enqueue(event_type="x",channels=("fts","fts"))
    with pytest.raises(ValueError):
        worker.consume(channel="",handler=lambda *args: None)


def test_projection_worker_uses_shared_embedding_provider(monkeypatch):
    from types import SimpleNamespace
    from agent_memory_core import projection_worker

    configured = SimpleNamespace(model_id="qwen3-embedding:0.6b")
    monkeypatch.setattr("agent_memory_core.providers.build_embedder",
                        lambda: configured)
    assert projection_worker._load_embedder(None) is configured


def test_projection_worker_custom_embedder_override_wins(monkeypatch):
    from types import SimpleNamespace
    from agent_memory_core import projection_worker, providers

    custom = lambda _claim: ("custom-model", [0.0] * 384)
    monkeypatch.setattr(projection_worker.importlib, "import_module",
                        lambda _name: SimpleNamespace(embed=custom))
    monkeypatch.setattr(providers, "build_embedder",
                        lambda: pytest.fail("shared provider should not override custom"))
    assert projection_worker._load_embedder("custom_provider:embed") is custom


def test_projection_worker_vector_inference_runs_outside_database_transaction():
    from types import SimpleNamespace
    from agent_memory_core.projection_worker import _consume_vector_batch
    from agent_memory_core.projections import PostgresProjectionHandlers

    class Connection:
        in_transaction = False
        selected = False
        advisory_locked = False
        allow_advisory_lock = True

        class Transaction:
            def __init__(self, conn): self.conn = conn
            def __enter__(self): self.conn.in_transaction = True
            def __exit__(self, *_): self.conn.in_transaction = False

        def transaction(self): return self.Transaction(self)

        def execute(self, query, params=()):
            if "pg_try_advisory_lock" in query:
                self.advisory_locked = self.allow_advisory_lock
                return SimpleNamespace(fetchone=lambda: (self.advisory_locked,))
            if "pg_advisory_unlock" in query:
                was_locked = self.advisory_locked
                self.advisory_locked = False
                return SimpleNamespace(fetchone=lambda: (was_locked,))
            if "SELECT status, available_at" in query:
                return SimpleNamespace(fetchone=lambda: ("pending", True))
            if "SELECT d.event_id" in query:
                if self.selected or params[0]:
                    return SimpleNamespace(fetchone=lambda: None)
                self.selected = True
                return SimpleNamespace(fetchone=lambda: (
                    "event-1", "tenant-1", "memory-1", "memory.claim.created", {}))
            if "FROM memory_claims" in query:
                return SimpleNamespace(fetchone=lambda: (
                    "memory-1", "room", "preference", {"level": "quiet"}, "source-1"))
            if "SELECT EXISTS" in query:
                return SimpleNamespace(fetchone=lambda: (False,))
            return SimpleNamespace(fetchone=lambda: None)

    class Embedder:
        model_id = "qwen3-embedding:0.6b"
        def __call__(self, claim):
            assert conn.in_transaction is False
            assert conn.advisory_locked is True
            assert claim["predicate"] == "preference"
            return self.model_id, [0.0] * 512

    conn = Connection()
    stored = []
    projection_handlers = PostgresProjectionHandlers(embedder=Embedder())
    handlers = SimpleNamespace(
        prepare_vector=projection_handlers.prepare_vector,
        persist_vector=lambda db, tenant, memory_id, model_id, vector:
            stored.append((db.in_transaction, db.advisory_locked, tenant,
                           memory_id, model_id, len(vector))),
    )

    class Worker:
        def consume(self, *, channel, handler, limit, filter_event_id):
            assert channel == "vector" and limit == 1 and filter_event_id == "event-1"
            with conn.transaction():
                handler(conn, "tenant-1", "event-1", "memory-1",
                        "memory.claim.created", {})
            return 1

    assert _consume_vector_batch(Worker(), conn, handlers, limit=1) == 1
    assert stored == [(True, True, "tenant-1", "memory-1",
                       "qwen3-embedding:0.6b", 512)]
    assert conn.advisory_locked is False


def test_projection_worker_skips_vector_when_another_worker_owns_its_lock():
    from types import SimpleNamespace
    from agent_memory_core.projection_worker import _consume_vector_batch

    class Connection:
        in_transaction = False
        selected = False

        class Transaction:
            def __init__(self, conn): self.conn = conn
            def __enter__(self): self.conn.in_transaction = True
            def __exit__(self, *_): self.conn.in_transaction = False

        def transaction(self): return self.Transaction(self)

        def execute(self, query, params=()):
            if "pg_try_advisory_lock" in query:
                return SimpleNamespace(fetchone=lambda: (False,))
            if "SELECT d.event_id" in query:
                if params[0]:
                    return SimpleNamespace(fetchone=lambda: None)
                return SimpleNamespace(fetchone=lambda: (
                    "event-1", "tenant-1", "memory-1", "memory.claim.created", {}))
            pytest.fail(f"Unexpected SQL in advisory-lock test: {query}")

    conn = Connection()
    handlers = SimpleNamespace(
        prepare_vector=lambda *_args: pytest.fail("busy task must not run inference"),
    )

    class Worker:
        def consume(self, **_kwargs):
            pytest.fail("busy task must not be acknowledged")

    assert _consume_vector_batch(Worker(), conn, handlers, limit=1) == 0


def _vector_batch_path_fakes(*, current_state=("pending", True),
                             prepare_error=None, persist_error=None):
    """Small in-memory collaborators for lock cleanup and no-ack assertions."""
    from types import SimpleNamespace

    class Connection:
        in_transaction = False

        def __init__(self):
            self.selected = False
            self.advisory_locked = False
            self.unlock_count = 0
            self.deferred_updates = []

        class Transaction:
            def __init__(self, conn): self.conn = conn
            def __enter__(self): self.conn.in_transaction = True
            def __exit__(self, *_): self.conn.in_transaction = False

        def transaction(self): return self.Transaction(self)

        def execute(self, query, params=()):
            if "pg_try_advisory_lock" in query:
                self.advisory_locked = True
                return SimpleNamespace(fetchone=lambda: (True,))
            if "pg_advisory_unlock" in query:
                self.unlock_count += 1
                was_locked = self.advisory_locked
                self.advisory_locked = False
                return SimpleNamespace(fetchone=lambda: (was_locked,))
            if "SELECT status, available_at" in query:
                return SimpleNamespace(fetchone=lambda: current_state)
            if "SET available_at=clock_timestamp()" in query:
                self.deferred_updates.append(params)
                return SimpleNamespace(fetchone=lambda: None)
            if "SELECT d.event_id" in query:
                if self.selected or params[0]:
                    return SimpleNamespace(fetchone=lambda: None)
                self.selected = True
                return SimpleNamespace(fetchone=lambda: (
                    "event-1", "tenant-1", "memory-1", "memory.claim.created", {}))
            pytest.fail(f"Unexpected SQL in vector lock test: {query}")

    conn = Connection()
    prepare_calls = []
    persist_calls = []

    def prepare(*_args):
        prepare_calls.append(True)
        if prepare_error:
            raise prepare_error
        return "memory-1", "embed-model", [0.0] * 384

    def persist(*_args):
        persist_calls.append(True)
        if persist_error:
            raise persist_error

    handlers = SimpleNamespace(prepare_vector=prepare, persist_vector=persist)

    class Worker:
        def __init__(self):
            self.acknowledged = []
            self.handler_errors = []
            self.calls = 0

        def consume(self, *, channel, handler, limit, filter_event_id):
            assert channel == "vector" and limit == 1
            assert filter_event_id == "event-1"
            self.calls += 1
            try:
                with conn.transaction():
                    handler(conn, "tenant-1", "event-1", "memory-1",
                            "memory.claim.created", {})
            except Exception as exc:
                # ProjectionWorker records retry state, but does not ack a
                # failed handler; model that boundary without a database.
                self.handler_errors.append(exc)
                return 0
            self.acknowledged.append("event-1")
            return 1

    return conn, handlers, Worker(), prepare_calls, persist_calls


def test_projection_worker_releases_vector_lock_when_prepare_fails():
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes(
        prepare_error=RuntimeError("embedding provider failed"))

    assert _consume_vector_batch(worker, conn, handlers, limit=1) == 0
    assert prepare_calls == [True]
    assert persist_calls == []
    assert len(worker.handler_errors) == 1
    assert worker.acknowledged == []
    assert conn.advisory_locked is False and conn.unlock_count == 1


def test_projection_worker_releases_vector_lock_when_persist_fails():
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes(
        persist_error=RuntimeError("database write failed"))

    assert _consume_vector_batch(worker, conn, handlers, limit=1) == 0
    assert prepare_calls == [True]
    assert persist_calls == [True]
    assert len(worker.handler_errors) == 1
    assert worker.acknowledged == []
    assert conn.advisory_locked is False and conn.unlock_count == 1


def test_projection_worker_releases_vector_lock_when_delivery_is_already_done():
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes(
        current_state=("done", False))

    assert _consume_vector_batch(worker, conn, handlers, limit=1) == 0
    assert prepare_calls == [] and persist_calls == []
    assert worker.calls == 0 and worker.acknowledged == []
    assert conn.advisory_locked is False and conn.unlock_count == 1


@pytest.mark.parametrize("error_type,code,retry_after", [
    ("busy", "admission_busy", 2.0),
    ("pressure", "admission_memory_pressure", 30.0),
    ("uncertain", "admission_uncertain", 30.0),
    ("status", "admission_backend_status_unavailable", 30.0),
    ("state", "admission_state_unavailable", 30.0),
])
def test_projection_worker_defers_gateway_rejection_without_attempt_or_ack(
        error_type, code, retry_after, caplog):
    from agent_memory_core.model_admission import (
        ModelAdmissionBackendStatusUnavailable, ModelAdmissionBusy,
        ModelAdmissionMemoryPressure, ModelAdmissionStateUnavailable,
        ModelAdmissionUncertain)
    from agent_memory_core.projection_worker import _consume_vector_batch

    classes = {
        "busy": ModelAdmissionBusy,
        "pressure": ModelAdmissionMemoryPressure,
        "uncertain": ModelAdmissionUncertain,
        "status": ModelAdmissionBackendStatusUnavailable,
        "state": ModelAdmissionStateUnavailable,
    }
    error = classes[error_type](code, retry_after)
    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes(
        prepare_error=error)

    assert _consume_vector_batch(worker, conn, handlers, limit=20) == 0
    assert prepare_calls == [True] and persist_calls == []
    assert worker.calls == 0 and worker.acknowledged == []
    assert worker.handler_errors == []
    assert len(conn.deferred_updates) == 1
    delay, jitter, stored_code, event_id = conn.deferred_updates[0]
    assert delay == retry_after and 0 < jitter <= 3
    assert stored_code == code and event_id == "event-1"
    assert conn.advisory_locked is False and conn.unlock_count == 1
    expected_level = "ERROR" if error_type == "uncertain" else "WARNING"
    assert any(record.levelname == expected_level and code in record.message
               for record in caplog.records)


def test_projection_worker_does_not_claim_vector_after_stop():
    from types import SimpleNamespace
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn = SimpleNamespace(
        transaction=lambda: pytest.fail("stopped worker must not query for work"))
    assert _consume_vector_batch(None, conn, None, limit=20,
                                 should_stop=lambda: True) == 0


def test_projection_worker_finishes_inflight_vector_before_stopping():
    from threading import Event
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes()
    stopping = Event()
    queries = []
    execute = conn.execute
    prepare = handlers.prepare_vector

    def record_query(query, params=()):
        queries.append(query)
        return execute(query, params)

    def stop_during_inference(*args):
        stopping.set()
        return prepare(*args)

    conn.execute = record_query
    handlers.prepare_vector = stop_during_inference
    assert _consume_vector_batch(worker, conn, handlers, limit=20,
                                 should_stop=stopping.is_set) == 1
    assert prepare_calls == [True] and persist_calls == [True]
    assert worker.acknowledged == ["event-1"]
    assert conn.advisory_locked is False and conn.unlock_count == 1
    assert sum("SELECT d.event_id" in query for query in queries) == 1


def test_projection_worker_stop_before_inference_releases_vector_lock():
    from threading import Event
    from agent_memory_core.projection_worker import _consume_vector_batch

    conn, handlers, worker, prepare_calls, persist_calls = _vector_batch_path_fakes()
    stopping = Event()
    execute = conn.execute

    def stop_after_lock(query, params=()):
        result = execute(query, params)
        if "SELECT status, available_at" in query:
            stopping.set()
        return result

    conn.execute = stop_after_lock
    assert _consume_vector_batch(worker, conn, handlers, limit=20,
                                 should_stop=stopping.is_set) == 0
    assert prepare_calls == [] and persist_calls == []
    assert worker.calls == 0 and worker.acknowledged == []
    assert conn.advisory_locked is False and conn.unlock_count == 1


@pytest.mark.parametrize("stop_after,expected_channels", [
    ("fts", ["fts"]),
    ("graph", ["fts", "graph"]),
    ("idle", ["fts", "graph", "vector"]),
])
def test_projection_worker_stops_between_channels_and_wakes_idle_wait(
        monkeypatch, stop_after, expected_channels):
    from threading import Event
    from types import SimpleNamespace
    from agent_memory_core import projection_worker, postgres, projections, worker_identity

    stopping = Event()
    signals = {}
    channels = []
    waits = []
    databases = []

    class Database:
        conn = object()
        closed = False

        def __init__(self, _dsn): databases.append(self)
        def close(self): self.closed = True

    class Worker:
        def __init__(self, _conn): pass

        def consume(self, *, channel, **_kwargs):
            channels.append(channel)
            if channel == stop_after:
                signals[projection_worker.signal.SIGTERM]()
            return 0

    def vector_batch(*_args, should_stop, **_kwargs):
        assert not should_stop()
        channels.append("vector")
        return 0

    def idle_wait(timeout):
        waits.append(timeout)
        signals[projection_worker.signal.SIGTERM]()
        return True

    monkeypatch.setenv("MEMORY_DSN", "unused")
    monkeypatch.setattr(projection_worker, "Event", lambda: stopping)
    monkeypatch.setattr(stopping, "wait", idle_wait)
    monkeypatch.setattr(projection_worker.signal, "signal",
                        lambda number, handler: signals.update({number: handler}))
    monkeypatch.setattr(projection_worker, "_load_embedder", lambda _spec: object())
    monkeypatch.setattr(projection_worker, "_consume_vector_batch", vector_batch)
    monkeypatch.setattr(postgres, "PostgresMemory", Database)
    monkeypatch.setattr(projections, "ProjectionWorker", Worker)
    monkeypatch.setattr(projections, "PostgresProjectionHandlers",
                        lambda **_kwargs: SimpleNamespace(full_text=None, graph=None))
    monkeypatch.setattr(worker_identity, "configured_worker_tenant", lambda: None)
    monkeypatch.setattr(worker_identity, "assert_worker_tenant", lambda *_args: None)

    projection_worker.run(poll_seconds=120, batch_size=20)

    assert channels == expected_channels
    assert waits == ([120] if stop_after == "idle" else [])
    assert len(databases) == 1 and databases[0].closed
