# Inward audit & closure strategy — 2026-12-01

**Status: diagnostic artifact, not User Story completion.** Written against the publicly inspectable AMC `main`, AMC PR #64 HEAD `eb83d0887c92055f255f1e4d550ed97b5d445b77`, PR #65 `0c983bb1147a58a7d9439f5534aa560e40445b55`, PR #71 `c1673868e5af3d7466ac9bb94b3981f1bb7f602a`, and AECI PR #49 `eb2f0b109baa938eb40f144a8a6d2ef62907ff13`. Any new commit invalidates same-HEAD evidence; retest.

## Thesis — one falsifiable gap, not a new agent framework

Candidate niche: **portable, bounded evidence of externally consequential agent actions**. An agent's statement, framework checkpoint, HTTP 200, provider journal entry, and a sensor observation are *different* kinds of evidence. A protocol must never infer one from another. Focus on an interoperable, fail-closed attestation/verification *profile*, with AMC owning canonical source and handoff evidence and AECI owning managed execution. Do not build duplicate task orchestrators, databases, or generic management dashboards.

The 2026 state of adjacent work matters. LangGraph provides checkpoint/interrupt/durable replay and explicitly requires idempotent treatment of side effects. OpenTelemetry GenAI conventions describe tool call tracing (`execute_tool`, `gen_ai.tool.call.id`); tracing itself does not prove a physical effect. OpenADR supplies protocol testing/certification methods for VTN/VEN boundaries; OpenFMB supplies interoperable grid-edge data models. These are adjacent or mature primitives, **not original contributions from AMC**. Sources: https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/interrupts.mdx ; https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/execute-tool.md ; https://www.openadr.org/certification ; https://openfmb.org/ .

## Evidence levels (non-negotiable)

- **SOURCE**: versioned code or schemas exist.
- **CI**: test run against *exact candidate SHA*, and skipped integration tests must be accounted for.
- **LIVE**: observed external system run with source, hardware/provider identity and failure artifacts.
- **INDEPENDENT**: an unrelated operator reproduces from public `main`, without the author.
- **ADOPTED**: independently maintained external code pins a released contract and uses it.
- **REFERRED**: third-party docs, reviews or upstream tests cite the actual mechanism because they need it.

Do not treat a failing or absent external test as a marketing issue; it is the primary product evidence.

## Direct audit findings

| Workstream | Code/evidence present | Not closed | Existing owner |
|---|---|---|---|
| AMC S01/S03/S04/S07 | REST, PostgreSQL canonical facts, revision/known_at; automated tests | independent public-main browser journey | AMC #57 |
| AMC S02/S06 / US-M01 | local/compatible model adapters, 12 multi-turn regression stories, diagnostic harness | 200+ human-adjudicated multi-turn Chinese set; real extractor and answer model runtime evidence; measured F1 and retrieval | AMC PR #65 |
| AMC S05/S08/S09/S10 | projections, webhook, outbox, opt-in DB fences | remote public webhook replay/idempotency, process crash/backup, all principals/tenants under DB access | AMC acceptance doc |
| AMC US-C01/C02 | handoff snapshots and 12 standalone offline ledger vectors on main via merged PR #69 | independently authenticated A/B, authoritative signed source, durable task terminal state, physical causality | AMC #68 |
| AMC PR #64 | controlled source registry/intent/fenced provider, SIGKILL test, strict signed-source denial; supplier-specific task type and terminal API check | restricted Worker DB login, independent authority/sensor, exact-HEAD full integration, production handler | AMC #67/#68 |
| AMC PR #71 | optional AWS/Alibaba/Azure candidates, canonical PG revalidation and mirror RRF de-dup | durable remote outbox, real vendor acceptance, billing, rollback, non-author run | AMC PR #71 |
| AECI PR #49 | real AgentScope runtime adapter, explicit target manifest, no fixture fallback intent | browser→publish→target real run, identity, live AMD/Ollama, physical receipt | AECI PR #49, PHY-01 #24 |
| Edge Router v26 PR #5 | dataset provenance and candidate intake | full source pair replay, semantic labels, real-model turn and hardware execution | Edge PR #5 |

**Root cause:** independently testable components are accumulating faster than one credible third-party, end-to-end experience; duplicate AMC/AECI execution ambition amplifies maintenance.

## Immediate Pareto correction: single safe vertical slice

The example must use a **disposable non-mains lab LED or emulator plus an independent read-only observer**, never a production window/ventilation/real home actuator. Start offline with process-separated fake transport, then conduct authorized physical test. The chain is:

1. A (authenticated principal) records a versioned authorized intended effect and `effect_key`, then exits.
2. B (distinct authenticated principal) receives bounded handoff; fresh canonical revision, grants, source signer and effect state are rechecked.
3. Existing AECI managed executor performs the ONLY allowed action using fenced claim; AMC does not create a second runner.
4. Force crash **after externally observed effect but before ACK**, then ensure UNKNOWN; never blind re-dispatch.
5. C (separate observer/client) reads source + two raw logs; record independently whether state matches, causal provenance holds, authorization is verified, and sensor independence holds.
6. Public report must truthfully distinguish `PASS_LEDGER_ONLY`, `OBSERVED_STATE_ONLY`, `AUTHORIZED_EFFECT_CONFIRMED`, `UNKNOWN`, `DENIED`, `FAIL` as **separate dimensions/claims**. Do not rename existing frozen v1 decisions without a versioned new profile.

**Highest-priority red tests**:
- Wrong tenant/principal: no dispatch, no information leakage.
- Source revoked after handoff and before intent: no dispatch.
- Source revoked after intent and before provider admission: no dispatch.
- Stale worker epoch: no effect.
- HTTP timeout/ACK lost: UNKNOWN, zero automatic repeated provider writes.
- Device reports expected value from *before* command: state-match only; no causality claimed.
- Sensor shares command backend: independence unverified.
- Model claims success while receipt missing: fail-closed.
- Observer JSON strings contain `source=hardware` without verifiable signature/provenance: cannot raise verification level.
- AECI fixture run presented as real: rejected.
- External consumer re-runs AMC reference verifier only: reproducer, not independent implementation.

## First acceptance slice (one atomic PR, not ten new stories)

**US-C02-S1: bounded principal-bound handoff to a terminal read-only result**.
Given an authenticated A-created task and a frozen claim revision, when A terminates and B uses a different principal, the system refuses a revoked/expired/wrong-principal handoff; permitted B creates at most one stable durable intent; C reads the task, intent and terminal/UNKNOWN disposition through public APIs. Required:
- Same candidate SHA for tests, test skips and resulting raw logs.
- Real PostgreSQL; explicit deny tests; no hardcoded privileged all-purpose Worker DSN.
- Test case must prove that same `task_id` retains business task type, required effects and terminal status, and an UNKNOWN never silently completes.
- Source authenticity and physical effect fields remain **UNVERIFIED** until independently proven.

The existing PR #64 is the natural integration owner. Do not merge new code into `main` merely because this audit exists.

## Second acceptance slice

**AECI US-LOCAL-01 / PHY-01**: real browser release→Target deploy→actual allowlisted Qwen AgentScope execution→read-only receipt, first with fixture separated, then on authorized safe lab hardware with independent sensor and post-effect SIGKILL. Own all physical control here. If operator/lab equipment is unavailable, preserve BLOCKED and publish a runnable fault-injection replay instead of asserting LIVE.

## External-dependence test

`python -I -S tools/run_continuity_vectors.py` now exists on public AMC main with 12 frozen vectors (PR #69). Publish independent instructions with pinned SHA (#70), request a *different implementation* plus a negative vector; a reference harness re-run is not adopter evidence. Then invite exactly one external runtime maintainer to attempt the smallest API boundary and publicly record PASS/FAIL/UNKNOWN and reproduction.

## Decision rules for pivots (evidence not prophecy)

- **30 days**: if no independent reproduction and internal install still needs author help, prioritize README/interface friction over new provider features.
- **60 days**: if no two independent integrations despite a working conformance suite, interview maintainers for contract mismatch; simplify schema and choose a narrower platform/vertical.
- **90 days**: if a competing standard fully covers actor/effect/freshness/independence with independent adoption, implement a compliant adapter and upstream negative vectors instead of maintaining a rival standard.
- **Never** fabricate traction, physical proof, partner endorsement or long-term moat. Tangible cumulative identity consists of pinned tests accepted upstream, public failure analyses, non-author adapters and operational deployment receipts.

## Today's conclusion

No closed US-C02 and no non-author dependency claim. The most important incremental improvement is to make *UNKNOWN* and evidence independence first-class interoperable outputs, with one real cross-process vertical slice, while suppressing framework proliferation. Preserve original Issue #57/#67/#68/#70 and AECI PHY-01 as authoritative closure gates. This audit is a design/traceability artifact only.
