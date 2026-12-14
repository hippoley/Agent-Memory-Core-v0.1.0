"""Optional AWS S3 Vectors / Alibaba OSS Vectors candidate-index adapter.

This is NOT a canonical memory store. The caller MUST re-fetch candidate
memory IDs from PostgreSQL with tenant/temporal/authorization checks.
No credentials, endpoints or raw claim contents are logged or persisted here.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import re
import struct
from urllib.parse import urlsplit
from typing import Any, Sequence

_COMMON_INDEX = re.compile(r"^[a-z][a-z0-9]{2,62}$")
_AWS_INDEX = re.compile(r"^[a-z0-9][a-z0-9.-]{2,62}$")
_BUCKET = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,30})[a-z0-9]$")


@dataclass(frozen=True)
class VectorBucketConfig:
    provider: str
    bucket: str
    index: str
    region: str
    dimensions: int
    endpoint_url: str | None = None

    def __post_init__(self) -> None:
        if self.provider not in {"aws", "aliyun"}:
            raise ValueError("provider must be aws or aliyun")
        if not _BUCKET.fullmatch(self.bucket):
            raise ValueError("vector bucket must be a lowercase DNS-safe name (3-32 chars)")
        index_pattern = _COMMON_INDEX if self.provider == "aliyun" else _AWS_INDEX
        if not index_pattern.fullmatch(self.index):
            raise ValueError("index name is not supported by this provider")
        if not self.region or not 1 <= self.dimensions <= 4096:
            raise ValueError("region and supported dimensions are required")
        if self.provider == "aliyun":
            if not self.endpoint_url:
                raise ValueError("aliyun requires explicit HTTPS vector bucket endpoint")
            url = urlsplit(self.endpoint_url)
            expected = rf"^{re.escape(self.bucket)}-[0-9]+\.{re.escape(self.region)}\.oss-vectors\.aliyuncs\.com$"
            if (url.scheme != "https" or not re.fullmatch(expected, url.hostname or "")
                    or url.username or url.password or url.port or url.path
                    or url.query or url.fragment):
                raise ValueError("aliyun endpoint must match the bucket, account and region")
        elif self.endpoint_url:
            raise ValueError("AWS custom endpoints are disabled by this adapter")


@dataclass(frozen=True)
class VectorCandidate:
    memory_id: str
    distance: float | None
    key: str


@dataclass(frozen=True)
class VectorQueryReport:
    """Per-call response admission counts, not ANN recall or completeness."""
    candidates: tuple[VectorCandidate, ...]
    received_count: int

    @property
    def rejected_count(self) -> int:
        return self.received_count - len(self.candidates)


def _vector(values: Sequence[float], dimension: int) -> list[float]:
    try:
        if len(values) != dimension:
            raise ValueError("vector dimension mismatch")
        result = []
        for x in values:
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                raise ValueError("vector must contain finite numeric values")
            value = float(x)
            struct.pack("!f", value)  # Reject binary32 overflow before remote I/O.
            result.append(value)
        return result
    except (TypeError, OverflowError, struct.error) as exc:
        raise ValueError("invalid float32 vector") from exc


def _float32_bytes(values: Sequence[float], dimension: int) -> bytes:
    """Validate and encode finite binary32 values without a third-party dependency."""
    try:
        return b"".join(struct.pack("!f", x) for x in _vector(values, dimension))
    except (TypeError, OverflowError, struct.error) as exc:
        raise ValueError("invalid float32 vector") from exc


def _safe_identity(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError(f"invalid {label}")
    return value


@dataclass(frozen=True)
class VectorBucketCapabilities:
    """Portable API is classic vector search; provider-specific features are opt-in."""
    vector_search: bool = True
    metadata_filter: bool = True
    enhanced_mode: bool = False
    fusion_mode: bool = False
    server_side_encryption_configurable: bool = False


def provider_capabilities(provider: str) -> VectorBucketCapabilities:
    if provider == "aws":
        return VectorBucketCapabilities(enhanced_mode=True, server_side_encryption_configurable=True)
    if provider == "aliyun":
        return VectorBucketCapabilities(fusion_mode=True)
    raise ValueError("unknown vector bucket provider")


class VectorBucketAdapter:
    """Inject a boto3 s3vectors client for offline tests, or construct it explicitly.

    Access policy must be tenant-scoped by the application; metadata filtering
    alone is NOT a security boundary. Prefer separate indexes where required.
    """

    def __init__(self, config: VectorBucketConfig, *, client: Any):
        self.config = config
        self.client = client
        self.capabilities = provider_capabilities(config.provider)

    @classmethod
    def from_boto3(cls, config: VectorBucketConfig, *,
                   aws_access_key_id: str | None = None,
                   aws_secret_access_key: str | None = None,
                   aws_session_token: str | None = None):
        import boto3
        args: dict[str, Any] = {"region_name": config.region}
        if config.provider == "aliyun":
            if not aws_access_key_id or not aws_secret_access_key:
                raise ValueError("aliyun requires explicitly supplied RAM credentials")
            args["endpoint_url"] = config.endpoint_url
        if aws_access_key_id is not None:
            args["aws_access_key_id"] = aws_access_key_id
        if aws_secret_access_key is not None:
            args["aws_secret_access_key"] = aws_secret_access_key
        if aws_session_token is not None:
            args["aws_session_token"] = aws_session_token
        return cls(config, client=boto3.client("s3vectors", **args))

    @staticmethod
    def key_for(tenant_id: str, memory_id: str, model_id: str) -> str:
        # Hash a length-prefixed tuple so delimiters cannot cause collisions.
        pieces = [_safe_identity(x, name).encode("utf-8")
                  for x, name in ((tenant_id, "tenant"), (memory_id, "memory"), (model_id, "model"))]
        data = b"".join(len(x).to_bytes(4, "big") + x for x in pieces)
        return "amc-v1-" + hashlib.sha256(data).hexdigest()

    def put(self, *, tenant_id: str, memory_id: str, model_id: str,
            embedding: Sequence[float]) -> str:
        vector = _vector(embedding, self.config.dimensions)
        key = self.key_for(tenant_id, memory_id, model_id)
        self.client.put_vectors(
            vectorBucketName=self.config.bucket, indexName=self.config.index,
            vectors=[{"key": key, "data": {"float32": vector},
                      "metadata": {"tenant_id": tenant_id, "memory_id": memory_id,
                                   "model_id": model_id}}],
        )
        return key

    def query(self, *, tenant_id: str, model_id: str,
              embedding: Sequence[float], top_k: int = 10) -> list[VectorCandidate]:
        return list(self.query_detailed(tenant_id=tenant_id, model_id=model_id,
                                        embedding=embedding, top_k=top_k).candidates)

    def query_detailed(self, *, tenant_id: str, model_id: str,
                       embedding: Sequence[float], top_k: int = 10) -> VectorQueryReport:
        _safe_identity(tenant_id, "tenant")
        _safe_identity(model_id, "model")
        if not 1 <= top_k <= 100:
            raise ValueError("top_k must be between 1 and 100")
        vector = _vector(embedding, self.config.dimensions)
        response = self.client.query_vectors(
            vectorBucketName=self.config.bucket, indexName=self.config.index,
            queryVector={"float32": vector}, topK=top_k,
            filter={"$and": [{"tenant_id": tenant_id}, {"model_id": model_id}]},
            returnMetadata=True, returnDistance=True,
        )
        results: list[VectorCandidate] = []
        seen: set[str] = set()
        if not isinstance(response, dict) or not isinstance(response.get("vectors"), list):
            raise ValueError("invalid vector query response")
        for row in response["vectors"]:
            if not isinstance(row, dict):
                continue
            metadata = row.get("metadata")
            if not isinstance(metadata, dict):
                continue
            memory_id = metadata.get("memory_id")
            key = row.get("key")
            if (metadata.get("tenant_id") != tenant_id
                    or metadata.get("model_id") != model_id
                    or not isinstance(memory_id, str)
                    or not 1 <= len(memory_id) <= 256
                    or not isinstance(key, str)
                    or memory_id in seen):
                continue  # Never accept a cross-tenant or mismatched provider response.
            try:
                if key != self.key_for(tenant_id, memory_id, model_id):
                    continue
                distance = row.get("distance")
                if distance is not None and (isinstance(distance, bool)
                        or not isinstance(distance, (int, float))
                        or not math.isfinite(distance)):
                    continue
            except (ValueError, OverflowError):
                continue
            seen.add(memory_id)
            results.append(VectorCandidate(memory_id, float(distance) if distance is not None else None, key))
        return VectorQueryReport(tuple(results), len(response['vectors']))

    def delete(self, *, tenant_id: str, memory_id: str, model_id: str) -> None:
        self.client.delete_vectors(
            vectorBucketName=self.config.bucket, indexName=self.config.index,
            keys=[self.key_for(tenant_id, memory_id, model_id)],
        )

    def verify_readback(self, *, tenant_id: str, memory_id: str, model_id: str,
                        embedding: Sequence[float]) -> str:
        """Read-only point observation, not search visibility or model attestation."""
        expected = _float32_bytes(embedding, self.config.dimensions)
        key = self.key_for(tenant_id, memory_id, model_id)
        try:
            response = self.client.get_vectors(
                vectorBucketName=self.config.bucket, indexName=self.config.index,
                keys=[key], returnData=True, returnMetadata=True,
            )
        except Exception:
            return "UNKNOWN"
        if not isinstance(response, dict) or not isinstance(response.get("vectors"), list):
            return "UNKNOWN"
        rows = response["vectors"]
        if not rows:
            return "UNKNOWN"
        if len(rows) != 1:
            return "FAIL"
        row = rows[0]
        if not isinstance(row, dict):
            return "UNKNOWN"
        if "key" in row and row["key"] != key:
            return "FAIL"
        metadata = row.get("metadata")
        identities = {"tenant_id": tenant_id, "memory_id": memory_id, "model_id": model_id}
        if isinstance(metadata, dict) and any(
            k in metadata and metadata[k] != v for k, v in identities.items()
        ):
            return "FAIL"
        if ("key" not in row or not isinstance(metadata, dict)
                or any(k not in metadata for k in identities)):
            return "UNKNOWN"
        data = row.get("data")
        if not isinstance(data, dict) or data.get("float32") is None:
            return "UNKNOWN"
        try:
            actual = _float32_bytes(data["float32"], self.config.dimensions)
        except ValueError:
            return "FAIL"
        return "PASS" if actual == expected else "FAIL"
