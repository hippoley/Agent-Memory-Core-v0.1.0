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
  -f compose.worker.yaml -f compose.temporal.yaml \
  up -d --no-deps --build memory-api memory-worker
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
