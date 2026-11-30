"""Deterministic local embedding implementation (RAG-002).

This is a reproducible hashing embedder, not a semantic model or accuracy
claim. It exists so ingestion, retrieval and citation packaging can be tested
end to end without credentials or network calls. A semantic embedding provider
can replace it through :class:`EmbeddingPort` without changing the pipeline.
"""

from __future__ import annotations

import hashlib
import json
import math
import re

from apex.knowledge.contracts import (
    DEFAULT_EMBEDDING_MODEL,
    DocumentChunk,
    EmbeddedChunk,
    EmbeddingPort,
)

TOKEN = re.compile(r"[a-z0-9]+")


class HashEmbedding:
    """Signed feature hashing with L2 normalization and stable metadata."""

    def __init__(self, dimensions: int = 128) -> None:
        if dimensions < 8 or dimensions > 4096:
            raise ValueError("dimensions must be between 8 and 4096")
        self.dimensions = dimensions

    @property
    def model_name(self) -> str:
        return DEFAULT_EMBEDDING_MODEL

    def embed(self, text: str) -> tuple[float, ...]:
        vector = [0.0] * self.dimensions
        for token in TOKEN.findall(text.lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            vector[0] = 1.0
            return tuple(vector)
        return tuple(round(value / norm, 12) for value in vector)


def embed_chunk(chunk: DocumentChunk, embedding: EmbeddingPort) -> EmbeddedChunk:
    """Bind a chunk to a deterministic embedding with a stable hash."""
    vector = embedding.embed(chunk.text)
    if not vector:
        raise ValueError("embedding produced an empty vector")
    payload = json.dumps(
        {"model": embedding.model_name, "vector": list(vector)},
        sort_keys=True,
        separators=(",", ":"),
    )
    return EmbeddedChunk(
        chunk=chunk,
        vector=vector,
        embedding_model=embedding.model_name,
        embedding_hash=hashlib.sha256(payload.encode("utf-8")).hexdigest(),
    )
