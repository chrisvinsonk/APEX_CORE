"""Heading-aware deterministic chunking for engineering documents (RAG-002).

Chunk boundaries depend only on the document text and versioned configuration.
Markdown headings refine the supplied section metadata; no external parser or
model is used. Instruction-like text is preserved as data and flagged so later
stages can refuse to treat it as an instruction.
"""

from __future__ import annotations

import hashlib
import re

from pydantic import model_validator

from apex.knowledge.contracts import (
    DocumentChunk,
    SourceDocument,
    StrictKnowledgeModel,
    compute_content_hash,
    contains_instruction_like_text,
)

HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
WHITESPACE = re.compile(r"\s+")


class ChunkConfig(StrictKnowledgeModel):
    max_chars: int = 1200
    overlap_chars: int = 200

    @model_validator(mode="after")
    def validate_bounds(self) -> ChunkConfig:
        if self.max_chars < 200 or self.max_chars > 8000:
            raise ValueError("max_chars must be between 200 and 8000")
        if self.overlap_chars < 0 or self.overlap_chars >= self.max_chars:
            raise ValueError("overlap_chars must be non-negative and smaller than max_chars")
        return self


class ChunkResult(StrictKnowledgeModel):
    chunks: tuple[DocumentChunk, ...]
    warnings: tuple[str, ...] = ()


def chunk_document(
    document: SourceDocument, config: ChunkConfig | None = None
) -> ChunkResult:
    """Split one validated document into bounded, source-linked chunks."""
    settings = config or ChunkConfig()
    warnings: list[str] = []
    if contains_instruction_like_text(document.text):
        warnings.append("INSTRUCTION_LIKE_DOCUMENT_TEXT")

    chunks: list[DocumentChunk] = []
    for section, text in _sections(document, settings.max_chars):
        for piece in _bounded_pieces(text, settings):
            ordinal = len(chunks)
            chunks.append(
                DocumentChunk(
                    chunk_id=_chunk_id(document.document_id, ordinal, section, piece),
                    document_id=document.document_id,
                    ordinal=ordinal,
                    section=section,
                    page=document.page,
                    text=piece,
                    content_hash=compute_content_hash(piece),
                    source_url=document.source_url,
                    title=document.title,
                    license_status=document.license_status,
                )
            )

    if not chunks:
        warnings.append("NO_CHUNKS_PRODUCED")
    return ChunkResult(chunks=tuple(chunks), warnings=tuple(warnings))


def _sections(document: SourceDocument, max_chars: int) -> tuple[tuple[str, str], ...]:
    sections: list[tuple[str, list[str]]] = []
    current = document.section
    lines: list[str] = []
    for line in document.text.replace("\r\n", "\n").split("\n"):
        heading = HEADING.match(line)
        if heading is not None:
            title = heading.group(1).strip()
            if title:
                if lines:
                    sections.append((current, lines))
                    lines = []
                current = title[:200]
            continue
        lines.append(line)
        if sum(len(item) + 1 for item in lines) >= max_chars:
            sections.append((current, lines))
            lines = []
    if lines:
        sections.append((current, lines))
    return tuple((section, "\n".join(lines).strip()) for section, lines in sections)


def _bounded_pieces(text: str, config: ChunkConfig) -> tuple[str, ...]:
    tokens = [token for token in WHITESPACE.split(text) if token]
    pieces: list[str] = []
    current: list[str] = []
    current_length = 0

    def flush() -> None:
        nonlocal current, current_length
        piece = " ".join(current).strip()
        if piece:
            pieces.append(piece)
        current = _overlap_words(piece, config.overlap_chars)
        current_length = sum(len(word) for word in current) + max(len(current) - 1, 0)

    for token in tokens:
        while len(token) > config.max_chars:
            if current:
                flush()
                current = []
                current_length = 0
            pieces.append(token[: config.max_chars])
            token = token[config.max_chars :]
        addition = len(token) + (1 if current else 0)
        if current and current_length + addition > config.max_chars:
            flush()
            addition = len(token)
        current.append(token)
        current_length += addition
    flush()
    # Overlap can repeat the final words; remove exact duplicate tails.
    if len(pieces) > 1 and pieces[-1] and pieces[-1] in pieces[-2]:
        pieces.pop()
    return tuple(pieces)


def _overlap_words(text: str, overlap_chars: int) -> list[str]:
    if overlap_chars == 0:
        return []
    selected: list[str] = []
    used = 0
    for word in reversed(text.split()):
        cost = len(word) + (1 if selected else 0)
        if used + cost > overlap_chars:
            break
        selected.insert(0, word)
        used += cost
    return selected


def _chunk_id(document_id: str, ordinal: int, section: str, text: str) -> str:
    payload = f"{document_id}|{ordinal}|{section}|{text}".encode()
    return hashlib.sha256(payload).hexdigest()[:32]
