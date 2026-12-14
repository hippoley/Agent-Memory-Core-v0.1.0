"""Offline Azure AI Search contract tests; no Azure credentials or network."""
import pytest
from agent_memory_core.azure_search import AzureSearchAdapter, AzureSearchConfig
from agent_memory_core.vector_bucket import VectorBucketAdapter


class Result:
    def __init__(self, succeeded=True, key=None):
        self.succeeded = succeeded
        self.key = key


class FakeAzure:
    def __init__(self):
        self.uploads = []
        self.searches = []
        self.deletes = []
        self.rows = []

    def upload_documents(self, **kwargs):
        self.uploads.append(kwargs)
        return [Result(key=kwargs['documents'][0]['id'])]

    def search(self, **kwargs):
        self.searches.append(kwargs)
        return self.rows

    def delete_documents(self, **kwargs):
        self.deletes.append(kwargs)
        return [Result(key=kwargs['documents'][0]['id'])]


def make_adapter(fake):
    config = AzureSearchConfig("https://amc-demo.search.windows.net",
                               "memory-index", 384)
    return AzureSearchAdapter(config, client=fake, vector_query_factory=lambda **k: k)


def test_azure_portable_contract_filters_and_validates_ids():
    fake = FakeAzure()
    adapter = make_adapter(fake)
    key = adapter.put(tenant_id="tenant's", memory_id="m1", model_id="embed1", embedding=[0.2]*384)
    assert key == VectorBucketAdapter.key_for("tenant's", "m1", "embed1")
    assert fake.uploads[0]["documents"][0]["embedding"] == [0.2]*384
    fake.rows = [
        {"id": key, "tenant_id": "tenant's", "memory_id": "m1", "model_id": "embed1", "@search.score": 0.8},
        {"id": "wrong", "tenant_id": "tenant's", "memory_id": "m2", "model_id": "embed1"},
        {"id": key, "tenant_id": "other", "memory_id": "m1", "model_id": "embed1"},
    ]
    hits = adapter.query(tenant_id="tenant's", model_id="embed1", embedding=[0.2]*384)
    assert [x.memory_id for x in hits] == ["m1"]
    assert hits[0].distance is None
    assert fake.searches[0]["filter"] == "tenant_id eq 'tenant''s' and model_id eq 'embed1'"
    assert fake.searches[0]["vector_filter_mode"] == "preFilter"
    adapter.delete(tenant_id="tenant's", memory_id="m1", model_id="embed1")
    assert fake.deletes[0]["documents"][0]["id"] == key


def test_bad_azure_endpoints_and_vectors_rejected():
    for endpoint in ("http://amc-demo.search.windows.net",
                     "https://other.example.com", "https://amc-demo.search.windows.net.evil.com",
                     "https://amc-demo.search.windows.net/path"):
        with pytest.raises(ValueError):
            AzureSearchConfig(endpoint, "memory-index", 384)
    fake = FakeAzure()
    adapter = make_adapter(fake)
    for bad in ([0.1], [float("inf")]*384):
        with pytest.raises(ValueError):
            adapter.put(tenant_id="t", memory_id="m", model_id="e", embedding=bad)
    with pytest.raises(ValueError):
        adapter.query(tenant_id="t", model_id="e", embedding=[0.1]*384, top_k=101)


def test_failed_document_index_result_must_raise():
    class Failed(FakeAzure):
        def upload_documents(self, **kwargs):
            return [Result(False, kwargs['documents'][0]['id'])]
    with pytest.raises(RuntimeError, match="indexing failed"):
        make_adapter(Failed()).put(tenant_id="t", memory_id="m", model_id="e", embedding=[0.1]*384)


@pytest.mark.parametrize("operation", ["put", "delete"])
@pytest.mark.parametrize("scenario", ["correct", "empty", "wrong_key", "duplicate",
                                      "missing_key", "failed", "truthy_string"])
def test_document_receipt_identity(operation, scenario):
    class ReceiptClient:
        def receipt(self, **kwargs):
            key = kwargs["documents"][0]["id"]
            row = Result(key=key)
            return {
                "correct": [row], "empty": [], "wrong_key": [Result(key="other")],
                "duplicate": [row, row], "missing_key": [Result()],
                "failed": [Result(False, key)], "truthy_string": [Result("true", key)],
            }[scenario]
        upload_documents = receipt
        delete_documents = receipt

    adapter = make_adapter(ReceiptClient())
    kwargs = dict(tenant_id="t", memory_id="m", model_id="e")
    if operation == "put":
        kwargs["embedding"] = [0.1] * 384
    if scenario == "correct":
        getattr(adapter, operation)(**kwargs)
    else:
        with pytest.raises(RuntimeError):
            getattr(adapter, operation)(**kwargs)


@pytest.mark.parametrize("scenario,expected", [
    ("correct", "PASS"), ("missing_vector", "UNKNOWN"),
    ("null_vector", "UNKNOWN"), ("missing_identity", "UNKNOWN"),
    ("timeout", "UNKNOWN"), ("malformed", "UNKNOWN"),
    ("wrong_key", "FAIL"), ("wrong_tenant", "FAIL"),
    ("wrong_memory", "FAIL"), ("wrong_model", "FAIL"),
    ("wrong_vector", "FAIL"), ("nan", "FAIL"), ("overflow", "FAIL"),
    ("wrong_dimension", "FAIL"), ("bool_vector", "FAIL"),
])
def test_azure_readback_read_only(scenario, expected):
    import struct
    from collections import UserDict
    key = VectorBucketAdapter.key_for("t", "m", "e")
    rounded = struct.unpack("!f", struct.pack("!f", 0.1))[0]

    class Reader:
        def get_document(self, **kwargs):
            assert kwargs == {"key": key, "selected_fields": [
                "id", "tenant_id", "memory_id", "model_id", "embedding"]}
            if scenario == "timeout":
                raise TimeoutError()
            if scenario == "malformed":
                return []
            row = UserDict(id=key, tenant_id="t", memory_id="m", model_id="e",
                           embedding=[rounded] * 384)
            if scenario == "missing_vector":
                del row["embedding"]
            if scenario == "null_vector":
                row["embedding"] = None
            if scenario == "missing_identity":
                del row["model_id"]
            for name, field in (("key", "id"), ("tenant", "tenant_id"),
                                ("memory", "memory_id"), ("model", "model_id")):
                if scenario == "wrong_" + name:
                    row[field] = "other"
            if scenario in ("wrong_vector", "nan", "overflow", "bool_vector"):
                row["embedding"][0] = {"wrong_vector": 0.2, "nan": float("nan"),
                                       "overflow": 1e100, "bool_vector": True}[scenario]
            if scenario == "wrong_dimension":
                row["embedding"].pop()
            return row

    assert make_adapter(Reader()).verify_readback(
        tenant_id="t", memory_id="m", model_id="e", embedding=[0.1]*384
    ) == expected


@pytest.mark.parametrize("provider", ["aws", "aliyun", "azure"])
@pytest.mark.parametrize("operation", ["put", "query", "verify_readback"])
@pytest.mark.parametrize("invalid", [1e100, 10**400, float("nan"), True])
def test_invalid_binary32_never_reaches_provider(provider, operation, invalid):
    from agent_memory_core.vector_bucket import VectorBucketConfig
    class NoIO:
        def __getattr__(self, name):
            pytest.fail("unexpected provider access: " + name)
    if provider == "azure":
        adapter = make_adapter(NoIO())
    else:
        endpoint = ("https://bucket-123.cn-hangzhou.oss-vectors.aliyuncs.com"
                    if provider == "aliyun" else None)
        adapter = VectorBucketAdapter(VectorBucketConfig(
            provider, "bucket", "idx", "cn-hangzhou" if endpoint else "us-east-1",
            384, endpoint), client=NoIO())
    kwargs = dict(tenant_id="t", model_id="e", embedding=[invalid]*384)
    if operation != "query":
        kwargs["memory_id"] = "m"
    with pytest.raises(ValueError):
        getattr(adapter, operation)(**kwargs)


@pytest.mark.parametrize("field", ["id", "tenant_id", "memory_id", "model_id"])
def test_vector_field_cannot_overwrite_identity(field):
    with pytest.raises(ValueError, match="conflicts with identity"):
        AzureSearchConfig("https://amc-demo.search.windows.net",
                          "memory-index", 384, vector_field=field)


def test_custom_vector_field_remains_supported():
    fake = FakeAzure()
    adapter = AzureSearchAdapter(AzureSearchConfig(
        "https://amc-demo.search.windows.net", "memory-index", 2, "custom_vector"),
        client=fake)
    key = adapter.put(tenant_id="t", memory_id="m", model_id="e", embedding=[0.1, 0.2])
    assert fake.uploads[0]["documents"] == [
        {"id": key, "tenant_id": "t", "memory_id": "m", "model_id": "e",
         "custom_vector": [0.1, 0.2]}]


def test_azure_mixed_search_rows_preserve_valid_mapping_candidates():
    from collections import UserDict
    fake = FakeAzure()
    def row(mid):
        return UserDict(id=VectorBucketAdapter.key_for("t", mid, "e"),
                        tenant_id="t", memory_id=mid, model_id="e")
    fake.rows = iter([
        row("first"), None, "bad", [],
        {"id": "bad", "tenant_id": "t", "model_id": "e", "memory_id": ""},
        {"id": "bad", "tenant_id": "t", "model_id": "e", "memory_id": "x"*257},
        {"id": "bad", "tenant_id": "t", "model_id": "e", "memory_id": chr(0xD800)},
        row("first"), row("last"),
    ])
    assert [hit.memory_id for hit in make_adapter(fake).query(
        tenant_id="t", model_id="e", embedding=[0.1]*384)] == ["first", "last"]


@pytest.mark.parametrize("rows", ["invalid", b"invalid", {"id": "bad"}])
def test_azure_malformed_envelope_is_not_empty_success(rows):
    fake = FakeAzure()
    fake.rows = rows
    with pytest.raises(ValueError, match="invalid Azure query response"):
        make_adapter(fake).query(tenant_id="t", model_id="e", embedding=[0.1]*384)
