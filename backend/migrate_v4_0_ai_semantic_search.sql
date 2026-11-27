-- v4.0 semantic retrieval. PostgreSQL 16 with pgvector is required.
-- Additive and idempotent: product/order/catalog data is never rewritten or deleted.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS product_embeddings (
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    embedding_model VARCHAR(120) NOT NULL,
    embedding_version VARCHAR(80) NOT NULL,
    embedding vector(1536) NOT NULL,
    document_hash VARCHAR(64) NOT NULL,
    embedded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (product_id, embedding_model, embedding_version)
);

CREATE INDEX IF NOT EXISTS ix_product_embeddings_cosine
    ON product_embeddings USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_product_embeddings_model_version
    ON product_embeddings (embedding_model, embedding_version);
