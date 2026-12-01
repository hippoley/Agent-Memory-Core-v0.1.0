"""Test-only Provider-side AMC fencing admission.

When enabled, the simulated Provider checks the actual PostgreSQL owner and
keeps the task row locked through its independent SQLite effect commit. This
closes the local-check-to-POST gap in the controlled test, but is NOT a
production cross-database atomic transaction or a general remote API contract.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os


@contextmanager
def provider_fence(event, headers):
    # Treat typoed security flags as DENY, not as opt-out. In particular,
    # FENCE=true and SIGNED_SOURCE=true must not silently select the
    # legacy bearer-only fixture mode. Accepted values are exactly 0/1;
    # absent flags retain the existing opt-in default for test fixtures.
    fence_flag = os.environ.get("PROVIDER_REQUIRE_AMC_FENCE", "0")
    source_flag = os.environ.get("PROVIDER_REQUIRE_SIGNED_SOURCE", "0")
    if fence_flag not in ("0", "1") or source_flag not in ("0", "1"):
        yield False
        return
    if fence_flag != "1":
        # A strict source policy must NEVER silently degrade to bearer-only
        # mode when the database fencing gate is disabled or misconfigured.
        yield source_flag != "1"
        return
    # A configuration error must deny admission, not explode into an
    # unclassified 500 or accidentally skip the authorization boundary.
    # Validate before importing the DB adapter or opening a connection.
    if (not isinstance(event, dict)
            or not isinstance(event.get("effect_key"), str)
            or not event["effect_key"]
            or not isinstance(event.get("request_id"), str)
            or not event["request_id"]
            or not isinstance(event.get("payload"), dict)
            or not callable(getattr(headers, "get", None))
            or not os.environ.get("MEMORY_TEST_DSN", "").strip()):
        yield False
        return
    # Validate the exact JSON bytes that will be fingerprinted BEFORE
    # contacting the database. json.dumps otherwise emits nonstandard NaN
    # and Infinity by default, which must never authorize an effect.
    try:
        canonical = json.dumps(event, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        yield False
        return
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    from agent_memory_core.postgres import PostgresMemory
    from agent_memory_core.worker_leases import DurableTaskLeaseStore, LeaseConflict

    tenant = headers.get("X-AMC-Tenant")
    task_id = headers.get("X-AMC-Task")
    worker = headers.get("X-AMC-Worker")
    try:
        epoch = int(headers.get("X-AMC-Epoch", ""))
    except (ValueError, TypeError):
        yield False
        return
    if not all([tenant, task_id, worker]) or epoch <= 0:
        yield False
        return
    db = PostgresMemory(os.environ["MEMORY_TEST_DSN"])
    try:
        with db.conn.transaction():
            try:
                # FOR UPDATE serializes ownership change with Provider commit.
                DurableTaskLeaseStore(db.conn).assert_current(
                    tenant_id=tenant, task_id=task_id,
                    worker_id=worker, lease_epoch=epoch, lock=True)
            except LeaseConflict:
                yield False
                return
            row = db.conn.execute(
                """SELECT e.request_sha256,e.request,e.status,
                          e.execution_worker_id,e.execution_lease_epoch
                   FROM memory_task_effects e
                   JOIN memory_durable_tasks t ON t.task_id=e.task_id
                   WHERE t.tenant_id=%s AND e.task_id=%s::uuid
                     AND e.effect_key=%s FOR UPDATE""",
                (tenant,task_id,event.get("effect_key")),
            ).fetchone()
            if (not row or row[0] != digest or row[1] != event
                    or row[2] != "executing" or row[3] != worker or row[4] != epoch):
                yield False
                return
            # For source-bound intentions, the Provider must recheck the
            # live source at admission, not trust the earlier Worker verdict.
            # This is a trusted resource-server DB lookup, NOT an Agent token.
            checkpoint_row = db.conn.execute(
                """SELECT checkpoint FROM memory_task_checkpoints
                   WHERE task_id=%s::uuid AND effect_key=%s
                     AND effect_request_sha256=%s
                   ORDER BY version ASC LIMIT 1""",
                (task_id, event["effect_key"], digest),
            ).fetchone()
            # Never use the latest unrelated task progress checkpoint:
            # authorization is attached to the exact effect-intent record.
            if checkpoint_row is None:
                yield False
                return
            checkpoint = checkpoint_row[0]
            if not isinstance(checkpoint, dict):
                yield False
                return
            if checkpoint.get("effect_request") != event:
                yield False
                return
            source = checkpoint.get("source_authority")
            # Strict verified-handoff simulation requires independently
            # registered source binding. A generic fenced effect remains
            # valid under the default (non-strict) fixture policy; it cannot
            # enter the verified Provider simply by retaining an old token.
            if source_flag == "1" and source is None:
                yield False
                return
            if source is not None:
                if (not isinstance(source, dict)
                        or any(not isinstance(source.get(field), str)
                               or not source[field]
                               for field in ("source_id", "subject_id", "predicate"))
                        or event.get("payload", {}).get("subject") != source["subject_id"]):
                    yield False
                    return
                active = db.conn.execute(
                    """SELECT 1 FROM memory_knowledge_source_revisions revision
                       JOIN memory_tenants tenant ON tenant.tenant_id=revision.tenant_id
                       JOIN memory_evidence_producer_keys producer
                         ON producer.issuer=revision.issuer
                        AND producer.key_id=revision.key_id
                       JOIN memory_principals principal
                         ON principal.principal_id=producer.principal_id
                       WHERE revision.tenant_id=%s
                         AND revision.subject_id=%s
                         AND revision.predicate=%s
                         AND revision.source_id=%s
                         AND revision.revoked_at IS NULL
                         AND tenant.status='active'
                         AND principal.status='active'
                         AND principal.principal_type='service'
                         AND producer.revoked_at IS NULL
                         AND producer.audience='amc-knowledge-source'
                         AND producer.not_before <= clock_timestamp()
                         AND (producer.expires_at IS NULL
                              OR producer.expires_at > clock_timestamp())
                       FOR SHARE OF revision,tenant,producer,principal""",
                    (tenant, source["subject_id"], source["predicate"],
                     source["source_id"]),
                ).fetchone()
                if active is None:
                    yield False
                    return
            yield True
    finally:
        db.close()
