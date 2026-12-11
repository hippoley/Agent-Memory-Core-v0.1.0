# Extended evolution audit, 2026-12-11

The trunk is evidence -> canonical PostgreSQL facts -> asynchronous projections
-> retrieval -> bounded reranking -> verified workflow receipts. A configured
capability is not evidence that this entire path has completed successfully.

## Confirmed gaps and next acceptance gates

* Reranking had no concurrent admission control and waited up to 90 seconds.
  Local OpenAI-compatible extraction, direct rerank and search rerank first
  gained a single nonblocking process-local slot.
  Timeout defaults to 30 seconds (`MEMORY_RERANK_TIMEOUT_SECONDS`, 1–90).
  Direct rerank returns 503 on busy/failure. Search keeps the hybrid retrieval
  order and reports `reranked=false`; callers can explicitly use `rerank=false`.
  Input and response sizes are bounded. These socket timeouts are not an
  end-to-end deadline, and extraction may make one corrective retry. No backend
  cancellation acknowledgment exists. Fault injection proved the original slot
  was process-local: a child process acquired it while its parent held it. Two
  consecutive 150 ms client timeouts also left two fake-backend requests active
  concurrently (`peak_active=2`).
* The 495 overlay therefore adds one internal, crash-durable AMC model gate for
  extraction, embedding and reranking across API, projection and Temporal worker
  processes. It accepts one non-streaming request, rejects concurrent calls
  immediately, buffers and validates the complete upstream response, and only
  then releases admission. A client disconnect test kept backend peak activity
  at one. Truncated HTTP and process-crash state remain fail-closed in a durable
  marker; no timeout clears it. Exclusive marker creation and a fixed container
  name prevent two gate processes from silently claiming the same volume.
  Background projection admission deferrals do not consume attempt budget or
  become dead letters. Query embedding deferral returns lexical results with a
  controlled `vector` degradation diagnostic.
  This gate covers only AMC clients configured for its internal URL. It does not
  serialize ASR/TTS or arbitrary callers of host port 11435, and memory reserve
  checks cannot prevent another process allocating immediately afterward.
* The projection worker now reads the same embedding provider settings as the
  API and reuses an existing vector for the configured model. Model inference
  runs outside a PostgreSQL transaction. A session advisory lock excludes
  duplicate inference for the same delivery across upgraded workers; it does
  not bound inference for different deliveries or API embedding requests.
  On 2026-12-11 all three channels had 200 completed deliveries and no pending
  or dead deliveries. Two real database sessions verified lock exclusion and
  successful acquisition after release.
* Worker shutdown stops starting vector tasks and later channels after the
  current task finishes. Idle polling wakes immediately on a stop request.
  The worker gets a 60-second container stop grace period, allowing the default
  30-second embedding socket timeout plus persistence. A stalled backend or
  database can still exceed this grace period; pending delivery replay is the
  recovery path. This is not a hard end-to-end shutdown deadline.
  Host-side guardian recovery uses the same 60-second worker stop allowance,
  with an 80-second command timeout; other components retain 20/40 seconds.
* NLU recovered from a confirmed Nacos startup race: missing startup config
  caused an unauthenticated Redis fallback and repeated `NOAUTH` errors.
  A mounted startup guard now waits for Nacos before starting Java. After
  deployment NLU was healthy with no new `NOAUTH`; ASR/TTS remained healthy.
  See `../voice-edge/README.md` for the exact isolated deployment command.
* Readiness checks PostgreSQL; capability discovery reports configuration.
  Neither proves embedding, graph projection, webhook delivery or workflow
  completion. Each needs a synthetic write -> receipt -> readback acceptance
  fixture with a unique test namespace and cleanup policy.
  A rebuild without `--env-file .env.local` exposed this on 2026-12-11: the
  API defaulted to `demo-home`, while all 200 claims belonged to the existing
  `home495-extended` tenant. PostgreSQL readiness passed but retrieval was empty.
  The 495 overlay now requires an explicit tenant. Load the existing environment
  file on every Compose operation, and verify a known tenant-scoped readback
  after replacement; do not move claims or regenerate vectors to fix this.
  After correction, a known claim read back successfully. Existing-vector search
  with reranking disabled passed 20/20 requests at concurrency 1 (P95 20.06 ms)
  and 20/20 at concurrency 2 (P95 21.87 ms), returning 10 hits with no degraded
  channel. These measurements exclude query embedding and model reranking.
  `scripts/verify_extended_readback.py` makes this check repeatable without
  writing data or invoking models. A simulated wrong-tenant process failed
  before issuing searches; the live container configuration was unchanged.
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
