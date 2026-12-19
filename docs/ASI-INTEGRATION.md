# ASI integration role — Agent Memory Core

**Current GitHub repository:** `Agent-Memory-Core-v0.1.0`  
**Final GitHub repository name:** `asi-memory-core`  
**Role in the 14-repository ASI platform:** canonical memory, provenance and durable memory-workflow implementation. Rename this repository in place to `asi-memory-core` after review, preserving its history; do not absorb it into a new State or Memory Plane monolith.

## Keep here
- PostgreSQL-backed canonical claims and bitemporal history.
- Source provenance, source revision, correction, contradiction and revocation semantics.
- Memory retrieval/indexing and its own API/Python SDK.
- Transactional outbox/change-feed/cursor replay and memory-specific Temporal workflows.
- Existing memory quality and continuity conformance suites.

## Integrate with
- `asi-memory-service`: platform-facing governance facade, policy and experience-promotion boundary.
- `asi-evidence-service`: provenance/evidence references for claims and promoted procedures.
- `asi-task-engine`: only where platform Task/Run/Step identity must correlate with an AMC-owned memory workflow; AMC retains its own workflow lifecycle.
- `asi-state-service`: consume state/evidence references when building claims, but never become the canonical device-state projector.

## Must not become
- The platform-wide Task Engine.
- High-frequency MQTT/IoT telemetry storage or canonical device-state authority.
- Action-time authorization or command dispatch.
- A source of executable skills merely because semantic retrieval found a similar memory.

## Acceptance boundary
A memory claim must retain source provenance, temporal validity and revocation lineage. A memory-backed procedure requires independent conformance and policy approval before execution. AMC workflow success is not proof of an external physical effect.

**Current maturity:** active implementation with substantial database, API, workflow and evaluation assets; individual claims remain tied to their tests and evidence.

## Final repository identity

- Final name: `asi-memory-core`
- Migration method: GitHub repository rename in place, not repository recreation.
- Required preservation: stable repository identity, all refs/branches/tags/releases/issues/PRs/actions history, security settings, secrets/environments, webhooks, collaborators and branch protections.
- Rename gate: merge this reviewed documentation PR, verify the target name is available, perform the rename through GitHub repository settings or the authenticated repository administration API, then verify the old URL redirects and update external references.
- No deletion: this repository is one of the 14 final repositories and must not be deleted or folded into another repository.
