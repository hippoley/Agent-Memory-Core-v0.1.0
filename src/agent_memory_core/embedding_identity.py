"""Experimental declared embedding-space identity; not artifact attestation.

Digests must be obtained from independently trusted evidence by the caller.
Matching declarations alone do not prove runtime identity or index freshness.
"""
from dataclasses import dataclass, asdict
import hashlib
import json
import re

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class EmbeddingSpaceIdentity:
    model_artifact: str
    tokenizer_artifact: str
    pipeline_artifact: str
    dimensions: int

    def __post_init__(self):
        for value in (self.model_artifact, self.tokenizer_artifact,
                      self.pipeline_artifact):
            if not isinstance(value, str) or not _DIGEST.fullmatch(value):
                raise ValueError("expected canonical SHA-256 artifact digest")
        if type(self.dimensions) is not int or not 1 <= self.dimensions <= 4096:
            raise ValueError("invalid embedding dimensions")

    @property
    def space_id(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True,
                             separators=(",", ":"), ensure_ascii=True)
        return "sha256:" + hashlib.sha256(
            b"amc-embedding-space-v1\x00" + payload.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class IndexIdentity:
    space: EmbeddingSpaceIdentity
    generation: str

    def __post_init__(self):
        if not isinstance(self.space, EmbeddingSpaceIdentity):
            raise ValueError("invalid embedding space")
        if (not isinstance(self.generation, str) or not self.generation
                or len(self.generation) > 256):
            raise ValueError("invalid index generation")


def compare_index_identity(expected: IndexIdentity,
                           observed: IndexIdentity | None) -> str:
    """Compare declarations only. MATCH is deliberately not verified PASS."""
    if not isinstance(expected, IndexIdentity):
        raise ValueError("expected index identity required")
    if not isinstance(observed, IndexIdentity):
        return "UNKNOWN"
    return "MATCH" if expected == observed else "MISMATCH"
