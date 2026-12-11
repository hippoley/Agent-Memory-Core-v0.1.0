495 deployment snapshots, 2026-12-05.

Private backups on 495: /home/qite-495/work/amc495/backups/20261205-persist
Includes full/extended source, pg_dumpall database dumps, object files and a live Temporal /tmp snapshot (not guaranteed transaction-consistent). Existing named volumes persist service data. Application containers had no writable-layer changes.

Compose files are reference deployment snapshots; adapt paths before use. Build images from repository Dockerfiles. Keep .env and production data out of Git.

For the existing Extended checkout, always select the saved production
environment and the existing project. Rebuild only the requested services:

```sh
cd /home/qite-495/work/amc495/extended
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml config --quiet
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml build \
  memory-model-gate memory-api memory-worker memory-temporal-worker
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml \
  up -d --no-deps memory-model-gate
docker exec amc495_extended-memory-model-gate-1 python -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8766/readyz',timeout=5).read().decode())"
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml \
  up -d --no-deps memory-api memory-worker memory-temporal-worker
docker exec -i amc495_extended-memory-api-1 python - --requests 20 --concurrency 2 \
  < scripts/verify_extended_readback.py
```

Do not substitute a generated demo environment. The 495 overlay requires
`MEMORY_TENANT_ID`; keep the existing production tenant and API key. A healthy
database is insufficient acceptance: verify retrieval of an existing claim
under the API-bound tenant, plus projection queue state, after replacement.

The readback tool compares the configured tenant with existing claims, verifies
a claim through the API, then uses its stored vector for optional search checks.
It writes no records and requests no embedding or reranking. Its JSON output
contains counts and timings, without credentials or claim contents. Omit
`--requests` for a single recall check without repeated searches.

The 495 overlay routes every AMC extractor, embedding and reranking call through
one internal `memory-model-gate`. It does not publish a host port. The gate
buffers the complete model response before releasing its one inference slot,
so an API timeout or disconnected caller cannot start overlapping AMC work.
It also requires configured host-memory and accelerator-memory reserves before
loading a cold model. These checks are admission safeguards, not proof that
ASR, TTS or another host process cannot consume resources immediately after a
check.

`/healthz` is process liveness. `/readyz` returns 503 when a crash left model
completion uncertain. The guardian logs `operator-required` and deliberately
does not delete that marker or restart-loop the gate. Do not clear it by age.
The safe recovery is disruptive and must be scheduled when no voice session is
running: stop AMC model clients and the gate, restart the Ollama user service so
old inference cannot still be running, then run the explicit reconciliation and
bring the services back:

```sh
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml \
  stop memory-api memory-worker memory-temporal-worker memory-model-gate
systemctl --user restart ollama.service
docker compose --project-name amc495_extended --env-file .env.local \
  -f compose.yaml -f compose.app.yaml -f compose.495.yaml \
  -f compose.worker.yaml -f compose.temporal.yaml \
  run --rm --no-deps -T memory-model-gate python -m agent_memory_core.model_gate \
  reconcile --confirm-gate-stopped-and-backend-restarted
```

After reconciliation, repeat the normal `up` and readback commands above.
