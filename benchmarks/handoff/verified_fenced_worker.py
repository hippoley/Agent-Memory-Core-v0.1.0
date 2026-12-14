"""Experimental composed knowledge + fenced intent gateway.

This controlled probe does not grant the Agent B runtime a Provider token.
Only a dedicated Worker process can read the source trust registry and
register an effect intent. Signed knowledge DOES NOT authorize execution;
the existing fenced lease is independently required.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time

from agent_memory_core.postgres_source_authority import review_registry_handoff_claim
from agent_memory_core.sdk import MemoryClient

from benchmarks.handoff.fenced_worker import register_intent


def main():
    p = argparse.ArgumentParser()
    for arg in ("task-id", "handoff-id", "subject-id", "source-envelope"):
        p.add_argument("--"+arg, required=True)
    a = p.parse_args()
    tenant = os.environ["MEMORY_TENANT_ID"]
    # Untrusted Agent A/B cannot pass a forged accepted packet to the verifier;
    # the dedicated Worker obtains it using the authenticated AMC API.
    with MemoryClient(os.environ["MEMORY_API_URL"],
                      os.environ["MEMORY_API_KEY"], tenant_id=tenant) as api:
        accepted = api.accept_handoff(a.handoff_id, target_agent="agent-B")
    with open(a.source_envelope, encoding="utf-8") as handle:
        signed = json.load(handle)
    def verify_source_in_intent_transaction(conn):
        # The source registry, current revision and producer key are locked
        # until the fenced effect intent commits or the transaction rolls back.
        decision = review_registry_handoff_claim(
            conn=conn, accepted_handoff=accepted,
            signed_source_envelope=signed,
            tenant_id=tenant, subject_id=a.subject_id,
            predicate="payment_period",
            proposed_value={"payment_period": "quarterly"},
            requested_use="plan",
        )
        # Test-only deterministic barrier. The outer register_intent
        # transaction still holds FOR SHARE source/key locks at this point.
        gate = os.environ.get("AMC_TEST_SOURCE_ADMISSION_GATE")
        if gate and decision.state == "VERIFIED":
            marker = Path(gate)
            marker.write_text("source-verified-lock-held", encoding="utf-8")
            until = time.monotonic() + 15
            while not Path(gate + ".release").exists():
                if time.monotonic() >= until:
                    raise TimeoutError("source-admission test barrier timed out")
                time.sleep(0.02)
        return decision

    result = register_intent(
        tenant_id=tenant, task_id=a.task_id, handoff_id=a.handoff_id,
        subject_id=a.subject_id, period="quarterly",
        source_gate=verify_source_in_intent_transaction,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
