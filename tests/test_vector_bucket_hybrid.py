"""Dual cloud candidates never bypass AMC canonical SQL revalidation."""
from datetime import datetime, timezone
from types import SimpleNamespace

from agent_memory_core.hybrid import HybridMemorySearch

VALID_ID = "11111111-1111-4111-8111-111111111111"
STALE_ID = "22222222-2222-4222-8222-222222222222"


class CanonicalConn:
    def execute(self, sql, params):
        if "WHERE id=ANY" in sql:
            assert params[1] == "tenant-a"
            assert len(params) == 6  # canonical tenant + bitemporal bounds
            assert all(len(mid) == 36 for mid in params[0])
            if VALID_ID not in params[0]:
                return []
            return [(VALID_ID, "room", "status", {"value": "open"}, "source-1",
                     datetime.now(timezone.utc), datetime.now(timezone.utc))]
        raise AssertionError("unexpected SQL")


class CanonicalStore:
    conn = CanonicalConn()

    def vector_search(self, **kwargs):
        raise ConnectionError("local vector service unavailable")


class FakeCloud:
    def __init__(self, ids=None, fail=False):
        self.ids = ids or []
        self.fail = fail
        self.calls = []

    def query(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise ConnectionError("cloud unavailable")
        return [SimpleNamespace(memory_id=x) for x in self.ids]


def test_cloud_candidates_rechecked_against_canonical_records():
    aws = FakeCloud([VALID_ID, STALE_ID])
    aliyun = FakeCloud([VALID_ID])
    report = HybridMemorySearch(
        CanonicalStore(), vector_buckets={"aws": aws, "aliyun": aliyun}
    ).search_detailed(tenant_id="tenant-a", query="", embedding=[0.1] * 384,
                      model_id="model-v1", limit=5)
    assert [h.memory_id for h in report.hits] == [VALID_ID]
    assert report.hits[0].channels == ("vector_aliyun", "vector_aws")
    assert report.channels_used == ("vector_aliyun", "vector_aws")
    assert "vector" in report.degraded_channels
    assert aws.calls[0]["tenant_id"] == aliyun.calls[0]["tenant_id"] == "tenant-a"


def test_cloud_failure_does_not_fake_success():
    report = HybridMemorySearch(
        CanonicalStore(), vector_buckets={"aws": FakeCloud(fail=True),
                                          "aliyun": FakeCloud([VALID_ID])}
    ).search_detailed(tenant_id="tenant-a", query="", embedding=[0.1] * 384,
                      model_id="model-v1")
    assert report.hits[0].memory_id == VALID_ID
    assert "vector_aws" in report.degraded_channels
    assert "vector_aliyun" in report.channels_used


def test_unknown_provider_is_rejected():
    import pytest
    with pytest.raises(ValueError, match="unknown"):
        HybridMemorySearch(CanonicalStore(), vector_buckets={"untrusted": FakeCloud()})

def test_azure_candidates_are_canonically_revalidated_and_fail_independently():
    azure = FakeCloud([VALID_ID, STALE_ID])
    report = HybridMemorySearch(
        CanonicalStore(), vector_buckets={
            "azure": azure, "aws": FakeCloud(fail=True),
            "aliyun": FakeCloud([VALID_ID]),
        }
    ).search_detailed(
        tenant_id="tenant-a", query="", embedding=[0.1] * 384,
        model_id="model-v1", limit=5)
    assert [hit.memory_id for hit in report.hits] == [VALID_ID]
    assert report.hits[0].channels == ("vector_aliyun", "vector_azure")
    assert "vector_aws" in report.degraded_channels
    assert "vector_azure" in report.channels_used

def test_mirrored_cloud_hits_do_not_multiply_evidence_score():
    one = HybridMemorySearch(
        CanonicalStore(), vector_buckets={"aws": FakeCloud([VALID_ID])}
    ).search_detailed(tenant_id="tenant-a", query="", embedding=[0.1] * 384,
                      model_id="model-v1")
    three = HybridMemorySearch(
        CanonicalStore(), vector_buckets={
            "aws": FakeCloud([VALID_ID]),
            "aliyun": FakeCloud([VALID_ID]),
            "azure": FakeCloud([VALID_ID]),
        }
    ).search_detailed(tenant_id="tenant-a", query="", embedding=[0.1] * 384,
                      model_id="model-v1")
    assert one.hits[0].score == three.hits[0].score
    assert len(three.hits[0].channels) == 3


def test_malformed_provider_id_is_rejected_before_postgres_uuid_cast():
    cloud = FakeCloud(["not-a-uuid", VALID_ID])
    report = HybridMemorySearch(
        CanonicalStore(), vector_buckets={"azure": cloud}
    ).search_detailed(tenant_id="tenant-a", query="",
                      embedding=[0.1] * 384, model_id="model-v1")
    assert [hit.memory_id for hit in report.hits] == [VALID_ID]
    assert "malformed candidate IDs" in report.degraded_channels["vector_azure"]


def test_provider_failure_diagnostics_redact_sensitive_transport_payload():
    class SecretLeakingProvider:
        def query(self, **kwargs):
            raise ConnectionError("authorization=Bearer REDACT_THIS_SECRET endpoint=private.example")
    report = HybridMemorySearch(
        CanonicalStore(), vector_buckets={"aws": SecretLeakingProvider()}
    ).search_detailed(tenant_id="tenant-a", query="",
                      embedding=[0.1] * 384, model_id="model-v1")
    assert report.hits == ()
    assert "vector_aws" in report.degraded_channels
    assert "REDACT_THIS_SECRET" not in str(report.degraded_channels)
    assert "private.example" not in str(report.degraded_channels)


def test_pgvector_and_cloud_mirror_are_one_vector_family():
    class LocalWorkingStore(CanonicalStore):
        def vector_search(self, **kwargs):
            return [(VALID_ID, 0.1)]

    local = HybridMemorySearch(LocalWorkingStore()).search_detailed(
        tenant_id="tenant-a", query="", embedding=[0.1] * 384, model_id="model-v1")
    all_indices = HybridMemorySearch(
        LocalWorkingStore(), vector_buckets={
            "aws": FakeCloud([VALID_ID]), "aliyun": FakeCloud([VALID_ID]),
            "azure": FakeCloud([VALID_ID]),
        }
    ).search_detailed(
        tenant_id="tenant-a", query="", embedding=[0.1] * 384, model_id="model-v1")
    assert local.hits[0].score == all_indices.hits[0].score
    assert all_indices.hits[0].channels == (
        "vector", "vector_aliyun", "vector_aws", "vector_azure")


def test_cloud_provider_selection_bounds_billable_query_fanout():
    aws, aliyun, azure = FakeCloud([VALID_ID]), FakeCloud([VALID_ID]), FakeCloud([VALID_ID])
    search = HybridMemorySearch(CanonicalStore(),
        vector_buckets={"aws": aws, "aliyun": aliyun, "azure": azure})
    zero = search.search_detailed(tenant_id="tenant-a", query="",
        embedding=[0.1]*384, model_id="model-v1", cloud_providers=())
    assert zero.hits == ()
    assert not aws.calls and not aliyun.calls and not azure.calls
    only_azure = search.search_detailed(tenant_id="tenant-a", query="",
        embedding=[0.1]*384, model_id="model-v1",
        cloud_providers=("azure",))
    assert [h.memory_id for h in only_azure.hits] == [VALID_ID]
    assert len(azure.calls) == 1 and not aws.calls and not aliyun.calls
    assert only_azure.hits[0].channels == ("vector_azure",)


def test_cloud_provider_selection_rejects_misconfiguration_before_network():
    import pytest
    aws = FakeCloud([VALID_ID])
    search = HybridMemorySearch(CanonicalStore(), vector_buckets={"aws": aws})
    for bad in (("aliyun",), ("aws", "aws"), ["aws"], "aws"):
        with pytest.raises(ValueError, match="cloud_providers"):
            search.search_detailed(tenant_id="tenant-a", query="",
                embedding=[0.1]*384, model_id="model-v1", cloud_providers=bad)
    assert not aws.calls


def test_real_adapter_admission_diagnostics_reach_hybrid():
    from agent_memory_core.vector_bucket import VectorBucketAdapter, VectorBucketConfig
    from agent_memory_core.azure_search import AzureSearchAdapter, AzureSearchConfig
    class Client:
        rows = []
        def query_vectors(self, **kwargs):
            return {"vectors": self.rows}
        def search(self, **kwargs):
            return iter(self.rows)
    for provider in ("aws", "aliyun", "azure"):
        client = Client()
        if provider == "azure":
            adapter = AzureSearchAdapter(AzureSearchConfig(
                "https://amc-demo.search.windows.net", "memory-index", 384),
                client=client, vector_query_factory=lambda **k: k)
        else:
            endpoint = ("https://bucket-123.cn-hangzhou.oss-vectors.aliyuncs.com"
                        if provider == "aliyun" else None)
            adapter = VectorBucketAdapter(VectorBucketConfig(
                provider, "bucket", "idx", "cn-hangzhou" if endpoint else "us-east-1",
                384, endpoint), client=client)
        def row(mid):
            key = VectorBucketAdapter.key_for("tenant-a", mid, "model-v1")
            meta = dict(tenant_id="tenant-a", memory_id=mid, model_id="model-v1")
            return dict(id=key, **meta) if provider == "azure" else dict(key=key, metadata=meta)
        search = HybridMemorySearch(CanonicalStore(), vector_buckets={provider: adapter})
        def run(rows):
            client.rows = rows
            return search.search_detailed(tenant_id="tenant-a", query="",
                embedding=[0.1]*384, model_id="model-v1")
        channel = "vector_" + provider
        empty = run([])
        assert empty.hits == () and channel not in empty.degraded_channels
        rejected = run([None])
        assert rejected.hits == ()
        assert rejected.degraded_channels[channel] == "adapter rejected 1 candidates"
        mixed = run([None, row("not-a-uuid"), row(VALID_ID)])
        assert [h.memory_id for h in mixed.hits] == [VALID_ID]
        assert mixed.degraded_channels[channel] == (
            "adapter rejected 1 candidates; rejected 1 malformed candidate IDs")
        clean = run([row(VALID_ID)])
        assert channel not in clean.degraded_channels
        assert rejected.degraded_channels[channel] == "adapter rejected 1 candidates"


def test_azure_paging_failure_does_not_publish_partial_candidates():
    from agent_memory_core.azure_search import AzureSearchAdapter, AzureSearchConfig
    from agent_memory_core.vector_bucket import VectorBucketAdapter
    class Client:
        def search(self, **kwargs):
            yield dict(id=VectorBucketAdapter.key_for("tenant-a", VALID_ID, "model-v1"),
                       tenant_id="tenant-a", memory_id=VALID_ID, model_id="model-v1")
            raise ConnectionError("private transport detail")
    adapter = AzureSearchAdapter(AzureSearchConfig(
        "https://amc-demo.search.windows.net", "memory-index", 384),
        client=Client(), vector_query_factory=lambda **k: k)
    report = HybridMemorySearch(CanonicalStore(), vector_buckets={"azure": adapter}).search_detailed(
        tenant_id="tenant-a", query="", embedding=[0.1]*384, model_id="model-v1")
    assert report.hits == ()
    assert report.degraded_channels["vector_azure"] == "ConnectionError: remote vector query failed"


def test_concurrent_adapter_admission_reports_are_request_local():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from agent_memory_core.vector_bucket import VectorBucketAdapter, VectorBucketConfig
    from agent_memory_core.azure_search import AzureSearchAdapter, AzureSearchConfig

    for provider in ("aws", "aliyun", "azure"):
        barrier = Barrier(2, timeout=5)
        key = VectorBucketAdapter.key_for("tenant-a", VALID_ID, "model-v1")
        meta = dict(tenant_id="tenant-a", memory_id=VALID_ID, model_id="model-v1")
        class Client:
            def query_vectors(self, **kwargs):
                barrier.wait()
                return {"vectors": [dict(key=key, metadata=meta)]
                        if kwargs["queryVector"]["float32"][0] == 0.25 else [None, None]}
            def search(self, **kwargs):
                barrier.wait()
                if kwargs["vector_queries"][0]["vector"][0] == 0.25:
                    yield dict(id=key, **meta)
                else:
                    yield None
                    yield None
        if provider == "azure":
            adapter = AzureSearchAdapter(AzureSearchConfig(
                "https://amc-demo.search.windows.net", "memory-index", 384),
                client=Client(), vector_query_factory=lambda **k: k)
        else:
            endpoint = ("https://bucket-123.cn-hangzhou.oss-vectors.aliyuncs.com"
                        if provider == "aliyun" else None)
            adapter = VectorBucketAdapter(VectorBucketConfig(
                provider, "bucket", "idx", "cn-hangzhou" if endpoint else "us-east-1",
                384, endpoint), client=Client())
        search = HybridMemorySearch(CanonicalStore(), vector_buckets={provider: adapter})
        def run(value):
            return search.search_detailed(tenant_id="tenant-a", query="",
                embedding=[value]*384, model_id="model-v1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            good = pool.submit(run, 0.25)
            bad = pool.submit(run, 0.5)
            good, bad = good.result(timeout=10), bad.result(timeout=10)
        channel = "vector_" + provider
        assert [h.memory_id for h in good.hits] == [VALID_ID]
        assert channel not in good.degraded_channels
        assert bad.hits == ()
        assert bad.degraded_channels[channel] == "adapter rejected 2 candidates"
