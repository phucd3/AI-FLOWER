-- Explicit, idempotent migration by the migration owner; never runtime DDL.
-- The pgvector extension is a pre-existing release prerequisite.
CREATE TABLE IF NOT EXISTS public.product_image_embeddings (
    product_id integer NOT NULL REFERENCES public.products(id) ON DELETE CASCADE,
    image_url varchar(1000) NOT NULL,
    image_sha256 char(64) NOT NULL CHECK (image_sha256 ~ '^[0-9a-f]{64}$'),
    catalog_fingerprint char(64) NOT NULL CHECK (catalog_fingerprint ~ '^[0-9a-f]{64}$'),
    model_id varchar(100) NOT NULL CHECK (model_id = 'onnx-community/siglip2-base-patch16-224-ONNX'),
    model_revision char(40) NOT NULL CHECK (model_revision = 'dedd1e35000301332db9d8d769b3c0f9d5af72ad'),
    weights_sha256 char(64) NOT NULL CHECK (weights_sha256 = '03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa'),
    preprocessing_version varchar(100) NOT NULL CHECK (preprocessing_version = 'siglip2-rgb-bilinear224-mean05-std05-v1'),
    embedding vector(768) NOT NULL CHECK (abs(vector_norm(embedding)-1) <= 0.001),
    indexed_by integer NOT NULL REFERENCES public.users(id),
    indexed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (product_id,image_sha256,model_id,model_revision,weights_sha256,preprocessing_version)
);
-- Bounded exact cosine scan inside eligible IDs; never ANN before eligibility.
REVOKE ALL ON public.product_image_embeddings FROM PUBLIC;
DO $image_vector_grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='flower_commercial_api') THEN
        REVOKE ALL ON public.product_image_embeddings FROM flower_commercial_api;
        GRANT SELECT ON public.product_image_embeddings TO flower_commercial_api;
    END IF;
END
$image_vector_grants$;
