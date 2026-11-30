"""Immutable raw payload retention, canonical upserts and lineage storage.

The file-backed implementations are the local development store permitted by
the blueprint while ADR-004 (PostgreSQL system of record) remains Proposed.
Repositories are addressed through protocols so orchestration code does not
depend on a storage technology.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from apex.data_platform.canonical import (
    CANONICAL_SCHEMA_VERSION,
    CanonicalModel,
    Driver,
    Lap,
    Meeting,
    PitStop,
    RaceControlEvent,
    Season,
    Session,
    Stint,
    Team,
    TelemetrySample,
    WeatherSample,
)
from apex.data_platform.ports import ProviderName

LOG = logging.getLogger("apex.data_platform.persistence")
DEFAULT_DATA_DIR_ENV = "APEX_DATA_DIR"
DEFAULT_DATA_DIR = Path(".apex/data")

ENTITY_TYPES: dict[str, type[CanonicalModel]] = {
    "Season": Season,
    "Meeting": Meeting,
    "Session": Session,
    "Driver": Driver,
    "Team": Team,
    "Lap": Lap,
    "TelemetrySample": TelemetrySample,
    "WeatherSample": WeatherSample,
    "PitStop": PitStop,
    "Stint": Stint,
    "RaceControlEvent": RaceControlEvent,
}


class RawPayload(BaseModel):
    """An immutable provider response retained verbatim for reproducibility."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    provider_key: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    source_url: str | None = None
    retrieved_at: AwareDatetime
    content_type: str = "application/json"
    body: str
    content_hash: str = Field(min_length=64, max_length=64)
    ingestion_run_id: str | None = None
    schema_version: str = CANONICAL_SCHEMA_VERSION

    @model_validator(mode="after")
    def validate_hash(self) -> RawPayload:
        if self.content_hash != compute_content_hash(self.body):
            raise ValueError("content_hash does not match payload body")
        return self

    @classmethod
    def create(
        cls,
        provider: ProviderName,
        provider_key: str,
        endpoint: str,
        body: str,
        retrieved_at: datetime,
        source_url: str | None = None,
        ingestion_run_id: str | None = None,
    ) -> RawPayload:
        return cls(
            provider=provider,
            provider_key=provider_key,
            endpoint=endpoint,
            body=body,
            content_hash=compute_content_hash(body),
            retrieved_at=retrieved_at,
            source_url=source_url,
            ingestion_run_id=ingestion_run_id,
        )


def compute_content_hash(body: str) -> str:
    """Return the SHA-256 hex digest of a raw payload body."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def raw_payload_ref(payload: RawPayload) -> str:
    """Content-addressed reference reused by every store implementation."""
    return f"{payload.provider.value}/{payload.content_hash}.json"


def lineage_key(entry: LineageEntry) -> str:
    """Identity of a lineage fact, including its ingestion run and mapping."""
    return ":".join(
        (
            entry.provider.value,
            entry.raw_payload_ref,
            entry.ingestion_run_id,
            entry.mapping_version,
        )
    )


def data_root_from_env(env: Mapping[str, str] | None = None) -> Path:
    """Resolve the local storage root from configuration, without secrets."""
    values = os.environ if env is None else env
    configured = values.get(DEFAULT_DATA_DIR_ENV, "").strip()
    return Path(configured) if configured else DEFAULT_DATA_DIR


class LineageEntry(BaseModel):
    """Link between a canonical row, its raw payload and the ingestion run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entity_type: str
    entity_id: str = Field(min_length=1)
    provider: ProviderName
    raw_payload_ref: str = Field(min_length=1)
    ingestion_run_id: str = Field(min_length=1)
    mapping_version: str = CANONICAL_SCHEMA_VERSION
    recorded_at: AwareDatetime

    @model_validator(mode="after")
    def validate_entity_type(self) -> LineageEntry:
        if self.entity_type not in ENTITY_TYPES:
            raise ValueError(f"unknown canonical entity type: {self.entity_type}")
        return self


@runtime_checkable
class RawPayloadStorePort(Protocol):
    def save(self, payload: RawPayload) -> str:
        ...

    def load(self, ref: str) -> RawPayload | None:
        ...

    def find(self, provider: ProviderName, provider_key: str) -> str | None:
        ...


@runtime_checkable
class CanonicalRepositoryPort(Protocol):
    def upsert(self, entity: CanonicalModel) -> bool:
        ...

    def get(self, entity_type: str, entity_id: str) -> CanonicalModel | None:
        ...

    def all(self, entity_type: str) -> Sequence[CanonicalModel]:
        ...

    def record_lineage(self, entry: LineageEntry) -> None:
        ...

    def lineage_for(self, entity_id: str) -> Sequence[LineageEntry]:
        ...


class InMemoryRawPayloadStore:
    def __init__(self) -> None:
        self._payloads: dict[str, RawPayload] = {}
        self._index: dict[tuple[ProviderName, str], str] = {}

    def save(self, payload: RawPayload) -> str:
        ref = raw_payload_ref(payload)
        self._payloads[ref] = payload
        self._index[(payload.provider, payload.provider_key)] = ref
        return ref

    def load(self, ref: str) -> RawPayload | None:
        return self._payloads.get(ref)

    def find(self, provider: ProviderName, provider_key: str) -> str | None:
        return self._index.get((provider, provider_key))


class FileSystemRawPayloadStore:
    """Content-addressed JSON files with an atomic provider-key index."""

    def __init__(self, root: Path) -> None:
        self._root = root / "raw"
        self._root.mkdir(parents=True, exist_ok=True)
        self._index_path = self._root / "index.json"

    def save(self, payload: RawPayload) -> str:
        ref = raw_payload_ref(payload)
        target = self._root / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(target, payload.model_dump_json())
        index = self._read_index()
        index[f"{payload.provider.value}:{payload.provider_key}"] = ref
        _atomic_write(self._index_path, json.dumps(index, sort_keys=True))
        return ref

    def load(self, ref: str) -> RawPayload | None:
        target = _safe_child(self._root, ref)
        if target is None or not target.is_file():
            return None
        try:
            payload = RawPayload.model_validate_json(target.read_text(encoding="utf-8"))
        except ValueError as exc:
            LOG.warning("raw_payload_invalid ref=%s error=%s", ref, type(exc).__name__)
            return None
        if payload.content_hash != compute_content_hash(payload.body):
            LOG.warning("raw_payload_hash_mismatch ref=%s", ref)
            return None
        return payload

    def find(self, provider: ProviderName, provider_key: str) -> str | None:
        index = self._read_index()
        return index.get(f"{provider.value}:{provider_key}")

    def _read_index(self) -> dict[str, str]:
        if not self._index_path.is_file():
            return {}
        try:
            loaded = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            LOG.warning("raw_payload_index_invalid path=%s", self._index_path)
            return {}
        if not isinstance(loaded, dict):
            return {}
        return {str(k): str(v) for k, v in loaded.items()}


class InMemoryCanonicalRepository:
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], CanonicalModel] = {}
        self._lineage: dict[str, list[LineageEntry]] = {}

    def upsert(self, entity: CanonicalModel) -> bool:
        entity_type = type(entity).__name__
        key = (entity_type, entity.id)
        existing = self._records.get(key)
        changed = existing is None or existing != entity
        self._records[key] = entity
        return changed

    def get(self, entity_type: str, entity_id: str) -> CanonicalModel | None:
        _validate_entity_type(entity_type)
        return self._records.get((entity_type, entity_id))

    def all(self, entity_type: str) -> Sequence[CanonicalModel]:
        _validate_entity_type(entity_type)
        return tuple(
            entity for (kind, _), entity in self._records.items() if kind == entity_type
        )

    def record_lineage(self, entry: LineageEntry) -> None:
        entries = self._lineage.setdefault(entry.entity_id, [])
        if all(lineage_key(existing) != lineage_key(entry) for existing in entries):
            entries.append(entry)

    def lineage_for(self, entity_id: str) -> Sequence[LineageEntry]:
        return tuple(self._lineage.get(entity_id, ()))


class FileSystemCanonicalRepository:
    """JSON-file canonical store with deterministic idempotent upserts."""

    def __init__(self, root: Path) -> None:
        self._root = root / "canonical"
        self._lineage_root = root / "lineage"
        self._root.mkdir(parents=True, exist_ok=True)
        self._lineage_root.mkdir(parents=True, exist_ok=True)
        self._cache: dict[tuple[str, str], CanonicalModel] = {}
        self._lineage_cache: dict[str, dict[str, LineageEntry]] = {}
        for path in self._root.glob("*.jsonl"):
            entity_type = path.stem
            if entity_type not in ENTITY_TYPES:
                LOG.warning("unknown_canonical_file path=%s", path.name)
                continue
            model = ENTITY_TYPES[entity_type]
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    entity = model.model_validate_json(line)
                except ValueError as exc:
                    LOG.warning(
                        "canonical_record_invalid path=%s error=%s",
                        path.name,
                        type(exc).__name__,
                    )
                    continue
                self._cache[(entity_type, entity.id)] = entity
        for path in self._lineage_root.glob("*.json"):
            try:
                entry = LineageEntry.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                LOG.warning("lineage_invalid path=%s error=%s", path.name, type(exc).__name__)
                continue
            self._lineage_cache.setdefault(entry.entity_id, {})[lineage_key(entry)] = entry

    def upsert(self, entity: CanonicalModel) -> bool:
        entity_type = type(entity).__name__
        key = (entity_type, entity.id)
        existing = self._cache.get(key)
        changed = existing is None or existing != entity
        if not changed:
            return False
        self._cache[key] = entity
        target = self._root / f"{entity_type}.jsonl"
        lines = [
            stored.model_dump_json()
            for (kind, _), stored in sorted(self._cache.items())
            if kind == entity_type
        ]
        _atomic_write(target, "\n".join(lines) + ("\n" if lines else ""))
        return True

    def get(self, entity_type: str, entity_id: str) -> CanonicalModel | None:
        _validate_entity_type(entity_type)
        return self._cache.get((entity_type, entity_id))

    def all(self, entity_type: str) -> Sequence[CanonicalModel]:
        _validate_entity_type(entity_type)
        return tuple(
            entity for (kind, _), entity in self._cache.items() if kind == entity_type
        )

    def record_lineage(self, entry: LineageEntry) -> None:
        key = lineage_key(entry)
        entries = self._lineage_cache.setdefault(entry.entity_id, {})
        if key in entries:
            return
        entries[key] = entry
        safe_id = hashlib.sha256(entry.entity_id.encode("utf-8")).hexdigest()[:24]
        safe_key = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        target = self._lineage_root / f"{safe_id}-{safe_key}.json"
        _atomic_write(target, entry.model_dump_json())

    def lineage_for(self, entity_id: str) -> Sequence[LineageEntry]:
        return tuple(self._lineage_cache.get(entity_id, {}).values())


def _validate_entity_type(entity_type: str) -> None:
    if entity_type not in ENTITY_TYPES:
        raise ValueError(f"unknown canonical entity type: {entity_type}")


def _atomic_write(target: Path, content: str) -> None:
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(target)


def _safe_child(root: Path, ref: str) -> Path | None:
    candidate = (root / ref).resolve()
    base = root.resolve()
    if candidate == base or base not in candidate.parents:
        return None
    return candidate
