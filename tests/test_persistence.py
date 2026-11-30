"""Contract and integration tests for immutable persistence and lineage (DATA-005)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import CANONICAL_SCHEMA_VERSION, Lap, Session
from apex.data_platform.persistence import (
    DEFAULT_DATA_DIR,
    CanonicalRepositoryPort,
    FileSystemCanonicalRepository,
    FileSystemRawPayloadStore,
    InMemoryCanonicalRepository,
    InMemoryRawPayloadStore,
    LineageEntry,
    RawPayload,
    RawPayloadStorePort,
    compute_content_hash,
    data_root_from_env,
    lineage_key,
    raw_payload_ref,
)
from apex.data_platform.ports import DataClassification, ProviderName

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
BODY = '{"meeting_key":1250,"session_key":9001}'


def _payload(body: str = BODY, provider_key: str = "1250") -> RawPayload:
    return RawPayload.create(
        provider=ProviderName.OPENF1,
        provider_key=provider_key,
        endpoint="sessions",
        body=body,
        retrieved_at=NOW,
        source_url="https://api.openf1.org/v1/sessions",
        ingestion_run_id="run-1",
    )


def _session(entity_id: str = "openf1:session:9001") -> Session:
    return Session(
        id=entity_id,
        meeting_id="openf1:meeting:1250",
        session_type="Race",
        provenance={
            "provider": ProviderName.OPENF1,
            "provider_key": "9001",
            "source_timestamp": NOW,
            "ingestion_run_id": "run-1",
            "raw_payload_ref": raw_payload_ref(_payload()),
        },
        classification=DataClassification.OBSERVED,
    )


def _lineage(
    run_id: str = "run-1", mapping_version: str = CANONICAL_SCHEMA_VERSION
) -> LineageEntry:
    return LineageEntry(
        entity_type="Session",
        entity_id="openf1:session:9001",
        provider=ProviderName.OPENF1,
        raw_payload_ref=raw_payload_ref(_payload()),
        ingestion_run_id=run_id,
        mapping_version=mapping_version,
        recorded_at=NOW,
    )


def test_raw_payload_factory_hashes_original_body() -> None:
    payload = _payload()

    assert payload.content_hash == compute_content_hash(BODY)
    assert payload.body == BODY
    assert payload.provider is ProviderName.OPENF1
    assert payload.ingestion_run_id == "run-1"
    assert payload.retrieved_at == NOW
    assert payload.schema_version == CANONICAL_SCHEMA_VERSION


def test_raw_payload_rejects_wrong_hash_extra_fields_and_mutation() -> None:
    with pytest.raises(ValidationError, match="content_hash does not match"):
        RawPayload(
            provider=ProviderName.OPENF1,
            provider_key="1250",
            endpoint="sessions",
            body=BODY,
            content_hash="0" * 64,
            retrieved_at=NOW,
        )

    with pytest.raises(ValidationError):
        RawPayload.model_validate(
            {
                **_payload().model_dump(),
                "unexpected": "value",
            }
        )

    with pytest.raises(ValidationError):
        _payload().body = "{}"  # type: ignore[misc]


def test_stores_satisfy_raw_payload_contract_and_roundtrip(tmp_path: Path) -> None:
    stores = [InMemoryRawPayloadStore(), FileSystemRawPayloadStore(tmp_path)]

    for store in stores:
        assert isinstance(store, RawPayloadStorePort)
        payload = _payload()
        ref = store.save(payload)

        assert ref == raw_payload_ref(payload)
        assert store.find(ProviderName.OPENF1, "1250") == ref
        loaded = store.load(ref)
        assert loaded is not None
        assert loaded.body == BODY
        assert loaded.content_hash == payload.content_hash
        assert store.load("missing.json") is None


def test_filesystem_store_is_idempotent_and_detects_tampering(tmp_path: Path) -> None:
    store = FileSystemRawPayloadStore(tmp_path)
    payload = _payload()
    first = store.save(payload)
    second = store.save(payload)

    assert first == second
    assert len(list((tmp_path / "raw" / "openf1").glob("*.json"))) == 1

    target = tmp_path / "raw" / first
    tampered = payload.model_copy(update={"body": '{"meeting_key":1251}'})
    target.write_text(tampered.model_dump_json(), encoding="utf-8")
    assert store.load(first) is None


def test_filesystem_store_rejects_traversal_and_ignores_corrupt_files(tmp_path: Path) -> None:
    store = FileSystemRawPayloadStore(tmp_path)
    root = tmp_path / "raw"

    assert store.load("../index.json") is None
    assert store.load("/etc/passwd") is None

    (root / "bad.json").write_text("not json", encoding="utf-8")
    (root / "index.json").write_text("[]", encoding="utf-8")

    assert store.load("bad.json") is None
    assert store.find(ProviderName.OPENF1, "1250") is None


def test_canonical_repositories_satisfy_contract_and_upsert_idempotently(
    tmp_path: Path,
) -> None:
    repos = [
        InMemoryCanonicalRepository(),
        FileSystemCanonicalRepository(tmp_path),
    ]

    for repo in repos:
        assert isinstance(repo, CanonicalRepositoryPort)
        session = _session()
        assert repo.upsert(session) is True
        assert repo.upsert(session) is False
        assert repo.get("Session", session.id) == session
        assert repo.all("Session") == (session,)
        assert repo.all("Lap") == ()

        with pytest.raises(ValueError, match="unknown canonical entity type"):
            repo.get("Secret", "x")
        with pytest.raises(ValueError, match="unknown canonical entity type"):
            repo.all("Secret")


def test_filesystem_repository_reloads_valid_records_and_skips_corrupt_lines(
    tmp_path: Path,
) -> None:
    root = tmp_path / "data"
    first = FileSystemCanonicalRepository(root)
    session = _session()
    lap = Lap(
        id="openf1:lap:9001:1",
        session_id=session.id,
        driver_id="openf1:driver:44",
        lap_number=1,
        lap_time_s=88.4,
        provenance=session.provenance,
    )
    first.upsert(session)
    first.upsert(lap)

    target = root / "canonical" / "Lap.jsonl"
    target.write_text(target.read_text(encoding="utf-8") + "{broken json\n", encoding="utf-8")

    reloaded = FileSystemCanonicalRepository(root)
    assert reloaded.get("Session", session.id) == session
    assert reloaded.all("Lap") == (lap,)

    # A later change rebuilds the file from validated records only.
    changed_lap = lap.model_copy(update={"lap_time_s": 89.1})
    assert reloaded.upsert(changed_lap) is True
    assert "{broken json" not in target.read_text(encoding="utf-8")
    assert FileSystemCanonicalRepository(root).get("Lap", lap.id) == changed_lap


def test_lineage_is_deduped_per_run_and_mapping_then_persisted(tmp_path: Path) -> None:
    root = tmp_path / "data"
    repos = [InMemoryCanonicalRepository(), FileSystemCanonicalRepository(root)]

    for repo in repos:
        entry = _lineage()
        repo.record_lineage(entry)
        repo.record_lineage(entry)
        assert repo.lineage_for(entry.entity_id) == (entry,)

        next_run = _lineage(run_id="run-2")
        repo.record_lineage(next_run)
        assert repo.lineage_for(entry.entity_id) == (entry, next_run)

        remapped = _lineage(run_id="run-2", mapping_version="1.1.0")
        repo.record_lineage(remapped)
        assert len(repo.lineage_for(entry.entity_id)) == 3

        with pytest.raises(ValidationError):
            LineageEntry.model_validate({**entry.model_dump(), "entity_type": "Secret"})

    assert len(FileSystemCanonicalRepository(root).lineage_for("openf1:session:9001")) == 3


def test_lineage_key_includes_run_and_mapping() -> None:
    keys = {
        lineage_key(_lineage()),
        lineage_key(_lineage(run_id="run-2")),
        lineage_key(_lineage(mapping_version="1.1.0")),
    }

    assert len(keys) == 3


def test_data_root_configuration_is_explicit_and_ignores_blank_values() -> None:
    assert data_root_from_env({}) == DEFAULT_DATA_DIR
    assert data_root_from_env({"APEX_DATA_DIR": "   "}) == DEFAULT_DATA_DIR
    assert data_root_from_env({"APEX_DATA_DIR": "/tmp/apex-stage1"}) == Path("/tmp/apex-stage1")
