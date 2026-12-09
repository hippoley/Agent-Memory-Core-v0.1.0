# Extended evolution audit, 2026-12-09

The trunk is evidence -> canonical PostgreSQL facts -> asynchronous projections
-> retrieval -> bounded reranking -> verified workflow receipts. A configured
capability is not evidence that this entire path has completed successfully.

## Confirmed gaps and next acceptance gates

* Reranking had no concurrent admission control and waited up to 90 seconds.
  Direct rerank and search now share a single nonblocking process-local slot.
  Timeout defaults to 30 seconds (`MEMORY_RERANK_TIMEOUT_SECONDS`, 1–90).
  Busy/failure returns 503; there is no silent fallback ranking. This does not
  cancel inference already running on the upstream model, or coordinate other
  processes or the voice pipeline. Keep the API at one worker until a shared
  model admission service exists.
* Readiness checks PostgreSQL; capability discovery reports configuration.
  Neither proves embedding, graph projection, webhook delivery or workflow
  completion. Each needs a synthetic write -> receipt -> readback acceptance
  fixture with a unique test namespace and cleanup policy.
* Temporal uses a development SQLite server backed by a named volume. Persistence
  across replacement is not equivalent to production HA, backup or restoration
  verification. Preserve history and test a separate restored copy before any
  server migration.
* Dispatcher previously accumulated 1757 restarts during database unavailability.
  Startup dependency ordering alone does not handle runtime database outages.
  Next gate: bounded reconnect backoff with fencing/idempotency fault tests.
* Dedicated external task executor credentials and identity/OIDC are not deployed.
  Do not advertise these branches as production-complete. Do not enable them by
  weakening the existing scope/lease/fencing checks.
* Webhook API availability does not establish a deployed delivery worker.
  Next gate: signed local receiver, durable receipt and retry/dead-letter checks.

Prioritize these acceptance gates before increasing throughput or introducing
another inference engine. Preserve the existing 512-dimension model profile;
1024-dimension support does not justify silently re-embedding production data.
