"""Vector storage ports and adapters (RAG-003).

The in-memory store is local-development only. The Qdrant adapter talks only to
an injected client; it never constructs a network client itself, and the SDK is
imported lazily so tests cannot accidentally call a live service.
"""

from __future__ import annotations

import importlib
import logging
import math
import uuid
from collections.abc import Callable, Sequence
from typing import Any, Protocol, runtime_checkable

from apex.knowledge.contracts import DocumentChunk, EmbeddedChunk, VectorMatch

LOG = logging.getLogger("apex.knowledge.vector")


@runtime_checkable
class QdrantClientPort(Protocol):
    """The minimal Qdrant surface used by the retrieval adapter."""

    def collection_exists(self, collection_name: str) -> bool: ...

    def create_collection(self, collection_name: str, vectors_config: object) -> None: ...

    def upsert(self, collection_name: str, points: Sequence[object]) -> None: ...

    def query_points(self, collection_name: str, query: Sequence[float], limit: int) -> object: ...


class InMemoryVectorStore:
    """Deterministic cosine store for isolated tests and local development."""

    def __init__(self) -> None:
        self._items: dict[str, EmbeddedChunk] = {}

    def upsert(self, items: Sequence[EmbeddedChunk]) -> None:
        for item in items:
            self._items[item.chunk.chunk_id] = item

    def query(self, vector: Sequence[float], limit: int) -> tuple[VectorMatch, ...]:
        matches: list[VectorMatch] = []
        for key in sorted(self._items):
            score = _cosine(vector, self._items[key].vector)
            if score > 0.0:
                matches.append(VectorMatch(chunk=self._items[key].chunk, score=score))
        matches.sort(key=lambda match: (-match.score, match.chunk.chunk_id))
        return tuple(matches[:limit])


class QdrantVectorStore:
    """Qdrant adapter with explicit collection and vector-parameter injection."""

    def __init__(
        self,
        client: object,
        *,
        collection: str,
        dimensions: int,
        vector_params_factory: Callable[[int], object] | None = None,
    ) -> None:
        if not isinstance(client, QdrantClientPort):
            raise TypeError("client must implement QdrantClientPort")
        if dimensions < 8 or dimensions > 4096:
            raise ValueError("dimensions must be between 8 and 4096")
        self._client = client
        self._collection = collection
        self._dimensions = dimensions
        self._vector_params = vector_params_factory or qdrant_vector_params

    def upsert(self, items: Sequence[EmbeddedChunk]) -> None:
        if not items:
            return
        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=self._vector_params(self._dimensions),
            )
            LOG.info(
                "qdrant_collection_created collection=%s dimensions=%s",
                self._collection,
                self._dimensions,
            )
        points = [
            {
                "id": str(uuid.UUID(hex=item.chunk.chunk_id)),
                "vector": list(item.vector),
                "payload": {
                    "chunk": item.chunk.model_dump(mode="json"),
                    "embedding_model": item.embedding_model,
                    "embedding_hash": item.embedding_hash,
                },
            }
            for item in items
        ]
        self._client.upsert(collection_name=self._collection, points=points)
        LOG.info(
            "qdrant_upserted collection=%s chunk_count=%s", self._collection, len(points)
        )

    def query(self, vector: Sequence[float], limit: int) -> tuple[VectorMatch, ...]:
        if not self._client.collection_exists(self._collection):
            return ()
        response = self._client.query_points(
            collection_name=self._collection, query=list(vector), limit=limit
        )
        raw_points = _field(response, "points")
        if raw_points is None and isinstance(response, dict):
            raw_points = response.get("result", ())
        if not isinstance(raw_points, Sequence) or isinstance(raw_points, str | bytes):
            return ()

        matches: list[VectorMatch] = []
        for point in raw_points:
            payload = _field(point, "payload")
            score = _field(point, "score")
            if not isinstance(payload, dict) or not isinstance(score, int | float):
                continue
            if score <= 0.0:
                continue
            try:
                chunk = DocumentChunk.model_validate(payload.get("chunk"))
            except (TypeError, ValueError):
                LOG.warning("qdrant_invalid_payload collection=%s", self._collection)
                continue
            matches.append(VectorMatch(chunk=chunk, score=min(float(score), 1.0)))
        matches.sort(key=lambda match: (-match.score, match.chunk.chunk_id))
        return tuple(matches[:limit])


def qdrant_vector_params(size: int, distance: str = "Cosine") -> object:
    """Build real SDK vector parameters without importing the SDK eagerly."""
    try:
        models = importlib.import_module("qdrant_client.models")
    except ImportError as exc:
        raise RuntimeError(
            "qdrant-client is required to build Qdrant vector parameters; "
            "inject a factory when using an in-memory client double"
        ) from exc
    distance_value = getattr(getattr(models, "Distance", object), distance.upper(), None)
    vector_params = getattr(models, "VectorParams", None)
    if distance_value is None or vector_params is None:
        raise RuntimeError("qdrant-client models do not expose the requested configuration")
    return vector_params(size=size, distance=distance_value)


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        return 0.0
    numerator = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return max(0.0, min(1.0, numerator / (left_norm * right_norm)))


def _field(value: object, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)
