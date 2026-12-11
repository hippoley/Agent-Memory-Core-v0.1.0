"""Standalone projection worker process.

Run with MEMORY_DSN and the same MEMORY_EMBEDDING_* settings as memory-api.
An optional MEMORY_EMBEDDER=module:callable overrides the shared provider
factory for deployments that supply a custom local embedding function.
"""
from __future__ import annotations

import importlib
import logging
import os
import signal
from collections.abc import Callable
from threading import Event

from .model_admission import AdmissionDeferred, ModelAdmissionUncertain

logger = logging.getLogger(__name__)


def _load_embedder(spec: str | None):
    # Preserve custom callable overrides, while using the same provider
    # configuration as memory-api when no override is supplied.
    if spec:
        module_name, separator, attribute = spec.partition(":")
        if not separator:
            raise ValueError("MEMORY_EMBEDDER must use module:callable")
        value = getattr(importlib.import_module(module_name), attribute)
        if not callable(value):
            raise TypeError("Configured embedder is not callable")
        return value
    from .providers import build_embedder
    return build_embedder()


def _consume_vector_batch(worker, conn, handlers, *, limit: int,
                          should_stop: Callable[[], bool] | None = None) -> int:
    """Prepare model output outside SQL transactions, then persist and acknowledge.

    A session advisory lock coordinates vector inference across worker replicas
    without holding a delivery row lock while the local embedding provider runs.
    A stop request prevents new inference; an active task still persists and
    acknowledges its result before releasing the advisory lock.
    """
    completed = 0
    skipped_event_ids = []
    for _ in range(limit * 2):
        if should_stop is not None and should_stop():
            break
        with conn.transaction():
            row = conn.execute(
                """SELECT d.event_id,o.tenant_id,o.aggregate_id,o.event_type,o.payload
                   FROM memory_projection_deliveries d
                   JOIN memory_outbox o ON o.event_id=d.event_id
                   WHERE d.channel='vector' AND d.status='pending'
                     AND d.available_at<=clock_timestamp()
                     AND NOT (d.event_id = ANY(%s::uuid[]))
                   ORDER BY d.available_at,o.created_at,d.event_id
                   LIMIT 1""",
                (skipped_event_ids,),
            ).fetchone()
        if row is None:
            break
        event_id, tenant_id, aggregate_id, event_type, payload = row
        lock_key = f"amc:vector-delivery:{event_id}"
        with conn.transaction():
            locked = conn.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                (lock_key,),
            ).fetchone()[0]
        if not locked:
            skipped_event_ids.append(event_id)
            continue
        try:
            # The candidate was selected before the session lock was acquired.
            # Recheck status/time so a worker that finished in the meantime
            # does not cause a redundant model call.
            with conn.transaction():
                current = conn.execute(
                    """SELECT status, available_at<=clock_timestamp()
                       FROM memory_projection_deliveries
                       WHERE event_id=%s AND channel='vector'""",
                    (event_id,),
                ).fetchone()
            if current is None or current[0] != "pending" or not current[1]:
                skipped_event_ids.append(event_id)
                continue
            if should_stop is not None and should_stop():
                break
            try:
                prepared = handlers.prepare_vector(
                    conn, tenant_id, aggregate_id, payload)
            except AdmissionDeferred as exc:
                # Gateway admission means inference never started. Preserve the
                # task's attempt budget and make it eligible again after the
                # class-specific cooldown plus a small database-side jitter.
                with conn.transaction():
                    conn.execute(
                        """UPDATE memory_projection_deliveries
                           SET available_at=clock_timestamp()
                              + ((%s + random() * %s) * interval '1 second'),
                               last_error=%s
                           WHERE event_id=%s AND channel='vector'
                             AND status='pending'""",
                        (exc.retry_after, min(3.0, exc.retry_after * 0.1),
                         exc.code, event_id),
                    )
                log = logger.error if isinstance(exc, ModelAdmissionUncertain) else logger.warning
                log("Vector projection deferred by model gateway: code=%s retry_after=%ss",
                    exc.code, exc.retry_after)
                break
            except Exception as exc:
                # Reuse the worker's bounded retry/dead-letter policy. The failing
                # callback runs only after the model call has already exited.
                def fail(_conn, _tenant, _event, _aggregate, _type, _payload,
                         error=exc):
                    raise error
                worker.consume(channel="vector", handler=fail, limit=1,
                               filter_event_id=str(event_id))
                skipped_event_ids.append(event_id)
                continue

            def persist(_conn, current_tenant, _event, _aggregate, _type, _payload):
                if prepared is not None:
                    memory_id, model_id, vector = prepared
                    handlers.persist_vector(
                        _conn, current_tenant, memory_id, model_id, vector)

            completed += worker.consume(
                channel="vector", handler=persist, limit=1,
                filter_event_id=str(event_id))
            skipped_event_ids.append(event_id)
            if completed >= limit:
                break
        finally:
            with conn.transaction():
                conn.execute(
                    "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                    (lock_key,),
                )
    return completed


def run(*, poll_seconds: float = 1.0, batch_size: int = 20) -> None:
    if poll_seconds <= 0 or not 1 <= batch_size <= 100:
        raise ValueError("Invalid polling configuration")
    from .postgres import PostgresMemory
    from .projections import ProjectionWorker, PostgresProjectionHandlers
    from .worker_identity import configured_worker_tenant, assert_worker_tenant

    dsn = os.environ["MEMORY_DSN"]
    embedder = _load_embedder(os.getenv("MEMORY_EMBEDDER"))
    if embedder is None:
        logger.warning("Vector projection disabled: no embedding provider is configured")
    else:
        logger.info("Vector projection enabled: model=%s",
                    getattr(embedder, "model_id", "custom"))
    tenant_id = configured_worker_tenant()
    stopping = Event()

    def stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping.is_set():
        db = PostgresMemory(dsn)
        try:
            assert_worker_tenant(db, tenant_id)
            worker = ProjectionWorker(db.conn)
            handlers = PostgresProjectionHandlers(embedder=embedder)
            if stopping.is_set():
                break
            fts_done = worker.consume(channel="fts", handler=handlers.full_text, limit=batch_size)
            if stopping.is_set():
                break
            # AGE graph projection under principal-bound RLS is not yet
            # independently authorized; leave its delivery pending.
            graph_done = 0 if tenant_id else worker.consume(
                channel="graph", handler=handlers.graph, limit=batch_size)
            if stopping.is_set():
                break
            vector_done = 0
            if embedder is not None:
                vector_done = _consume_vector_batch(
                    worker, db.conn, handlers, limit=batch_size,
                    should_stop=stopping.is_set)
            if not (fts_done or graph_done or vector_done):
                stopping.wait(poll_seconds)
        finally:
            db.close()


if __name__ == "__main__":
    run(
        poll_seconds=float(os.getenv("MEMORY_PROJECTION_POLL_SECONDS", "1")),
        batch_size=int(os.getenv("MEMORY_PROJECTION_BATCH_SIZE", "20")),
    )
