"""The project's documents, and search over them by words and by meaning.

Vectors are compared in Python, because pgvector is not installed. That is fine for a few
thousand passages; a larger library needs pgvector.
"""

import hashlib
import math
import re
import uuid
from dataclasses import dataclass

from fastapi import status
from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.intelligence.llm import LlmProvider, ModelError
from app.models.intelligence import KnowledgeChunk, KnowledgeDocument

CHUNK_SIZE = 1200
MAX_VECTORS = 5000
_RANK_CONSTANT = 60


@dataclass(frozen=True, slots=True)
class Passage:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    kind: str
    text: str


def split(content: str) -> list[str]:
    """Cut a document at blank lines into passages of a readable size."""
    pieces: list[str] = []
    current = ""
    for paragraph in filter(None, (p.strip() for p in re.split(r"\n\s*\n", content))):
        while len(paragraph) > CHUNK_SIZE:
            cut = paragraph.rfind(" ", 0, CHUNK_SIZE)
            cut = cut if cut > 0 else CHUNK_SIZE
            pieces.append(paragraph[:cut])
            paragraph = paragraph[cut:].strip()
        if current and len(current) + len(paragraph) + 2 > CHUNK_SIZE:
            pieces.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
    return [*pieces, current] if current else pieces


def add_document(
    db: Session,
    *,
    title: str,
    kind: str,
    content: str,
    user_id: uuid.UUID,
    provider: LlmProvider | None,
) -> KnowledgeDocument:
    texts = split(content)
    try:
        vectors = provider.embed(texts) if provider else None
    except ModelError as exc:
        raise AppError(
            code="MODEL_UNAVAILABLE",
            message=str(exc),
            status_code=status.HTTP_502_BAD_GATEWAY,
        ) from exc
    document = KnowledgeDocument(
        title=title,
        kind=kind,
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        created_by=user_id,
    )
    db.add(document)
    db.flush()
    for ordinal, text in enumerate(texts):
        db.add(
            KnowledgeChunk(
                document_id=document.id,
                ordinal=ordinal,
                text=text,
                embedding=vectors[ordinal] if vectors else None,
                embedding_model=provider.embedding_model if vectors and provider else None,
            )
        )
    db.commit()
    return document


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    norm = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def search(
    db: Session,
    *,
    project_id: uuid.UUID,
    query: str,
    provider: LlmProvider | None,
    limit: int = 5,
) -> list[Passage]:
    """Merge the best passages by keyword and by meaning (reciprocal rank fusion)."""
    live = (KnowledgeDocument.project_id == project_id, KnowledgeDocument.is_active.is_(True))
    base = select(KnowledgeChunk.id).join(KnowledgeDocument).where(*live)
    rankings: list[list[uuid.UUID]] = []

    words = re.findall(r"[^\W_]{2,}", query)[:40]
    if words:
        # Any word may match: a question rarely uses every word of the rule that answers it.
        terms = func.to_tsquery(literal_column("'english'"), " | ".join(words))
        vector = func.to_tsvector(literal_column("'english'"), KnowledgeChunk.text)
        rankings.append(
            list(
                db.scalars(
                    base.where(vector.op("@@")(terms))
                    .order_by(func.ts_rank_cd(vector, terms).desc(), KnowledgeChunk.id)
                    .limit(limit * 4)
                )
            )
        )

    try:
        asked = provider.embed([query]) if provider else None
    except ModelError:
        asked = None  # Keyword search still answers.
    if asked and provider:
        rows = db.execute(
            select(KnowledgeChunk.id, KnowledgeChunk.embedding)
            .join(KnowledgeDocument)
            .where(*live, KnowledgeChunk.embedding_model == provider.embedding_model)
            .limit(MAX_VECTORS)
        ).all()
        scored = [(chunk_id, _cosine(asked[0], embedding)) for chunk_id, embedding in rows]
        scored.sort(key=lambda item: (-item[1], str(item[0])))
        rankings.append([chunk_id for chunk_id, score in scored[: limit * 4] if score > 0])

    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (_RANK_CONSTANT + position + 1)
    best = sorted(scores, key=lambda c: (-scores[c], str(c)))[:limit]
    found = {
        chunk.id: Passage(chunk.id, document.id, document.title, document.kind, chunk.text)
        for chunk, document in db.execute(
            select(KnowledgeChunk, KnowledgeDocument)
            .join(KnowledgeDocument)
            .where(KnowledgeChunk.id.in_(best), *live)
        )
    }
    return [found[c] for c in best if c in found]
