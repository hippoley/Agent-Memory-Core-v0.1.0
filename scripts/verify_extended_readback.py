"""Read-only tenant/readback acceptance; run inside memory-api via python - < script."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ACTIVE = """c.recorded_at<=CURRENT_TIMESTAMP
    AND (c.superseded_at IS NULL OR c.superseded_at>CURRENT_TIMESTAMP)
    AND c.valid_from<=CURRENT_TIMESTAMP
    AND (c.valid_to IS NULL OR c.valid_to>CURRENT_TIMESTAMP)"""
TABLES = ((384, "memory_embeddings"), (512, "memory_embeddings_512"),
          (1024, "memory_embeddings_1024"))


class VerificationError(Exception):
    """Messages are fixed codes, never upstream or business text."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise VerificationError("invalid_arguments")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise VerificationError("api_redirect_refused")


def request_json(base, key, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(base + path, data=data, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=10) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise VerificationError("api_response_too_large")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise VerificationError("invalid_api_response")
    return result


def error_flags(exc):
    flags = {"error_type": type(exc).__name__, "error_code":
             str(exc) if isinstance(exc, VerificationError) else "verification_failed"}
    if isinstance(exc, urllib.error.HTTPError):
        flags["http_status"] = exc.code
    return flags


def main(report):
    parser = Parser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--requests", type=int, default=0,
                        help="Optional searches using an existing vector; 0..100")
    parser.add_argument("--concurrency", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    if not 0 <= args.requests <= 100:
        raise VerificationError("requests_must_be_between_0_and_100")
    parsed = urllib.parse.urlsplit(args.url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise VerificationError("invalid_api_url")
    base = args.url.rstrip("/")
    if not all(os.getenv(name) for name in ("MEMORY_DSN", "MEMORY_TENANT_ID", "MEMORY_API_KEY")):
        raise VerificationError("required_environment_missing")
    import psycopg
    tenant, key = os.environ["MEMORY_TENANT_ID"], os.environ["MEMORY_API_KEY"]
    counts, flags = report["counts"], report["flags"]
    counts.update(requested=args.requests, completed=0, succeeded=0)
    flags.update(search_requested=bool(args.requests), max_inflight=args.concurrency)
    with psycopg.connect(os.environ["MEMORY_DSN"], connect_timeout=5) as conn:
        conn.read_only = True
        conn.execute("SET LOCAL statement_timeout='5s'")
        row = conn.execute(f"""SELECT count(*),
            count(*) FILTER (WHERE c.tenant_id=%s),
            count(*) FILTER (WHERE c.tenant_id=%s AND {ACTIVE})
            FROM memory_claims c""", (tenant, tenant)).fetchone()
        counts.update(database_claims=row[0], tenant_claims=row[1], tenant_active=row[2])
        if row[0] and not row[1]:
            raise VerificationError("database_has_claims_but_bound_tenant_is_empty")
        if not row[2]:
            raise VerificationError("no_active_claim_for_readback")
        chosen = None
        for dimension, table in TABLES:
            chosen = conn.execute(f"""SELECT c.id::text,c.subject_id,c.predicate,
                e.model_id,e.embedding::text FROM memory_claims c
                JOIN {table} e ON e.memory_id=c.id
                JOIN memory_embedding_models m ON m.tenant_id=c.tenant_id
                  AND m.model_id=e.model_id AND m.dimensions=%s
                WHERE c.tenant_id=%s AND {ACTIVE}
                ORDER BY c.recorded_at DESC,c.id LIMIT 1""", (dimension, tenant)).fetchone()
            if chosen:
                break
        flags["existing_vector"] = chosen is not None
        if chosen is None:
            chosen = conn.execute(f"""SELECT c.id::text,c.subject_id,c.predicate
                FROM memory_claims c WHERE c.tenant_id=%s AND {ACTIVE}
                ORDER BY c.recorded_at DESC,c.id LIMIT 1""", (tenant,)).fetchone()
    if chosen is None:
        raise VerificationError("active_claim_changed_during_verification")
    memory_id, subject, predicate = chosen[:3]
    path = "/v1/memories/" + urllib.parse.quote(subject, safe="")
    recalled = request_json(base, key, path + "?" + urllib.parse.urlencode({"predicate": predicate}))
    flags["recall_verified"] = any(item.get("id") == memory_id for item in recalled.get("items", []))
    if not flags["recall_verified"]:
        raise VerificationError("selected_database_claim_not_readable_via_api")
    if not args.requests:
        return
    if not flags["existing_vector"]:
        raise VerificationError("no_existing_vector_for_model_free_search_test")
    embedding = json.loads(chosen[4])
    if (len(embedding) != dimension or not any(embedding)
            or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in embedding)):
        raise VerificationError("invalid_existing_vector")
    body = {"query": (subject + " " + predicate)[:2000], "embedding": embedding,
            "model_id": chosen[3], "rerank": False, "limit": 100}
    stop = threading.Event()

    def search(_):
        if stop.is_set():
            return None
        start = time.perf_counter()
        try:
            result = request_json(base, key, "/v1/search", body)
            target = next((item for item in result.get("items", [])
                           if item.get("memory_id") == memory_id), None)
            if (result.get("reranked") is not False or "vector" in result.get("degraded_channels", {})
                    or target is None or "vector" not in target.get("channels", [])):
                raise VerificationError("search_did_not_verify_target_vector_without_reranking")
            return (time.perf_counter() - start) * 1000, None
        except Exception as exc:
            stop.set()
            return (time.perf_counter() - start) * 1000, error_flags(exc)

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = [result for result in pool.map(search, range(args.requests)) if result is not None]
    counts.update(completed=len(results), succeeded=sum(error is None for _, error in results))
    counts.update(failed=counts["completed"] - counts["succeeded"],
                  skipped=args.requests - counts["completed"])
    latencies = sorted(elapsed for elapsed, _ in results)
    report["percentile_ms"] = {"p" + str(p): round(latencies[math.ceil(len(latencies) * p / 100) - 1], 2)
                               for p in (50, 95, 99)}
    flags["search_verified"] = counts["succeeded"] == args.requests
    failures = [error for _, error in results if error]
    if failures:
        flags.update(failures[0])
        raise VerificationError("search_acceptance_failed")


if __name__ == "__main__":
    report = {"status": "pass", "counts": {}, "percentile_ms": {}, "flags": {
        "read_only": True, "model_calls_requested": False, "rerank_requested": False,
        "recall_verified": False, "search_verified": False, "counts_subject_to_database_rls": True}}
    try:
        main(report)
    except Exception as exc:
        report["status"] = "fail"
        if "error_type" not in report["flags"]:
            report["flags"].update(error_flags(exc))
    print(json.dumps(report, sort_keys=True))
    sys.exit(0 if report["status"] == "pass" else 1)
