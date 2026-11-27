from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.embedding_service import EmbeddingProvider, product_document_hash


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(format(value, ".9g") for value in vector) + "]"


def upsert_product_embedding(db: Session, product_id: int, document: str,
                             provider: EmbeddingProvider) -> bool:
    from app.services.embedding_service import EmbeddingProviderError

    document_hash = product_document_hash(document)
    unchanged = db.execute(text("""SELECT 1 FROM product_embeddings
        WHERE product_id=:product_id AND embedding_model=:model AND embedding_version=:version
          AND document_hash=:document_hash"""), {
        "product_id": product_id, "model": provider.model_name,
        "version": provider.version, "document_hash": document_hash,
    }).first()
    if unchanged:
        return False
    embed_document = getattr(provider, "embed_document", provider.embed_text)
    vector = embed_document(document)
    if len(vector) != 1536:
        raise EmbeddingProviderError("Embedding dimension must be 1536 for the configured pgvector index")
    db.execute(text("""INSERT INTO product_embeddings
        (product_id, embedding_model, embedding_version, embedding, document_hash, embedded_at)
        VALUES (:product_id, :model, :version, CAST(:embedding AS vector), :document_hash, CURRENT_TIMESTAMP)
        ON CONFLICT (product_id, embedding_model, embedding_version) DO UPDATE SET
          embedding=EXCLUDED.embedding, document_hash=EXCLUDED.document_hash,
          embedded_at=CURRENT_TIMESTAMP"""), {
        "product_id": product_id, "model": provider.model_name,
        "version": provider.version, "embedding": vector_literal(vector),
        "document_hash": document_hash,
    })
    return True


def semantic_candidate_ids(db: Session, query_embedding: list[float], model: str,
                           version: str, limit: int = 100) -> list[tuple[int, float]]:
    if len(query_embedding) != 1536:
        raise ValueError("Query embedding dimension must be 1536")
    rows = db.execute(text("""SELECT product_id,
          1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
        FROM product_embeddings
        WHERE embedding_model=:model AND embedding_version=:version
        ORDER BY embedding <=> CAST(:embedding AS vector)
        LIMIT :limit"""), {
        "embedding": vector_literal(query_embedding), "model": model,
        "version": version, "limit": max(1, min(int(limit), 500)),
    }).all()
    return [(int(row.product_id), float(row.similarity)) for row in rows]
