# Engineering knowledge retrieval (RAG-001–RAG-003)

The `apex.knowledge` module ingests approved engineering documents, chunks them deterministically, embeds them through an injectable port and retrieves cited evidence through an injectable vector port. It is provider-neutral and never imported by another domain module.

## Pipeline

1. `documents.py` validates `RawDocument` metadata, rejects restricted licences and stores a normalized document with a SHA-256 content hash. Reusing an identifier with different text is a `CONTENT_DRIFT` error, not an overwrite.
2. `chunking.py` splits text at heading boundaries into stable chunks with overlap. Each chunk has its own content hash and stable `chunk_id`; instruction-like text is flagged but preserved for review.
3. `embeddings.py` provides `HashEmbedding`, a deterministic local hashing embedder. It is **not** a semantic similarity or accuracy claim. Production embeddings require an injected `EmbeddingPort`.
4. `vector.py` provides `InMemoryVectorStore` for deterministic local use and `QdrantVectorStore`, which accepts an injected client and lazily imports `qdrant_client.models` only when a real client is supplied. No live Qdrant connection is created by `create_app()`.
5. `pipeline.py` indexes chunks and retrieves sanitized hits. Retrieved text is prefixed with `UNTRUSTED DOCUMENT TEXT:`; instruction-like content is flagged and never treated as trusted evidence. Every hit carries a `citation_id`, document, section, page and source URL. Empty retrieval returns `NO_RETRIEVED_EVIDENCE` instead of a guess.

## API

- `POST /api/v1/knowledge/documents` — returns `IndexReport` (`201`) or a typed error envelope; unsupported licences return `403 FORBIDDEN`.
- `POST /api/v1/knowledge/retrieval` — returns `RetrievalResult` with hits, warnings, embedding model and schema version.

The default app uses in-memory document and vector stores. These are local-development only; ADR-004 (durable system of record) remains Proposed. Inject `ApiDependencies(document_repository=..., vector_store=..., embedding=...)` for other adapters.

## Tests

`tests/test_knowledge_pipeline.py` covers licence checks, content drift, heading-aware chunking, deterministic embeddings, stable embedded-chunk hashes, sanitized retrieval, instruction-like flagging, empty warnings and a fake Qdrant client. No network, provider SDK, live vector service or model API is used.
