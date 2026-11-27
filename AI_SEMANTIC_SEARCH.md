# AI Semantic Search & Recommendation v4.0

## Status and scope

Phase 6A adds a configurable text-embedding interface, PostgreSQL/pgvector storage, a customer search endpoint, and backend marketplace filters. The existing deterministic `/ai/chat` endpoint remains intact and is the explicit fallback. The current local environment has no embedding URL/model/version configured, so ordinary local requests currently use that deterministic fallback until a provider is configured and products are indexed.

The existing image endpoint continues to analyze image colors locally. It does not use image embeddings or claim semantic image search. The catalog Search page is still local keyword/filter search.

## Architecture

```text
Customer conversation
    → privacy-filtered query and Vietnamese business-intent parsing
    → configured EmbeddingProvider.embed_text()
    → pgvector cosine-nearest candidates for model + version
    → active product/shop, budget, city/shop, flower/color/occasion filters
    → variant stock/preorder and delivery date/slot/capacity checks
    → Express address coordinates and shop radius check
    → semantic similarity with small verified business-fit/popularity boosts
    → product cards with eligibility, reasons, and matched constraints
```

The embedding model ranks product meaning. Backend code remains authoritative for price, active state, stock, preorder/preparation, delivery slots, shop capacity, delivery type, and Express radius. A candidate that cannot satisfy a requested delivery constraint is excluded; Express without an owned address with coordinates is returned as explicitly ineligible.

The ranking order starts with cosine similarity (`1 - cosine distance`). Verified parsed constraints receive small deterministic boosts; an eligible requested delivery and product review rating receive smaller additional boosts. Hard business filters run before ranking. `relevance_score` is the vector similarity; eligibility fields are separate and must be used to decide whether the current request can proceed.

## Embedding documents and privacy

`product_embedding_document()` uses public product name/description, category name/description, flower type, color, occasion, public shop name/city/district, active variant name/price/availability/preparation/stock/capacity, and option names/prices.

It does not read customer, order, seller account, or credential records. Both product text and conversational text pass through privacy filtering that removes email addresses, phone numbers, URLs, address-labeled text, and common credential assignments before provider calls. Provider inputs are not logged. No embedding vectors are returned to the browser.

## Provider configuration

Set these values in `backend/.env` (the example file contains blank values):

| Variable | Purpose |
| --- | --- |
| `AI_EMBEDDING_URL` | Embeddings HTTP endpoint accepting `model` and `input` JSON fields |
| `AI_EMBEDDING_API_KEY` | Optional bearer token; keep it server-side |
| `AI_EMBEDDING_MODEL` | Provider model name sent in the request |
| `AI_EMBEDDING_VERSION` | Local index version label; change it when re-indexing with a changed model/config |
| `AI_EMBEDDING_TIMEOUT_SECONDS` | Per-request timeout, default 5 seconds |
| `AI_EMBEDDING_DIMENSIONS` | Must be 1536 for this migration/index |
| `AI_EMBEDDING_CANDIDATE_LIMIT` | Maximum candidate count, default 100 and capped at 500 |

The provider must return either `{ "data": [{ "embedding": [ ... ] }] }` or `{ "embedding": [ ... ] }`, with exactly 1536 finite numeric values. Invalid responses, timeout, or provider errors fall back to the existing deterministic response. No vendor endpoint or secret is configured in the repository.

`EmbeddingProvider` defines `embed_text()`, `embed_image()`, `model_name`, `version`, and `dimensions`. Image embeddings are intentionally not implemented in this phase; `embed_image()` returns no vector.

## Vector storage and indexing

The Compose DB image is `pgvector/pgvector:0.8.7-pg16-trixie`, preserving PostgreSQL 16.15, the prior Debian trixie collation runtime, and the existing Compose volume. The startup upgrade and `backend/migrate_v4_0_ai_semantic_search.sql` are additive/idempotent: they enable `vector`, create `product_embeddings`, and create cosine HNSW plus model/version indexes. No product/order rows are deleted or rewritten by this migration.

Rows are keyed by product ID, embedding model, and embedding version. The stored fields are the 1536-dimensional vector, a SHA-256 document hash, and `embedded_at`. Re-indexing skips unchanged document hashes and upserts changed documents. Old model/version rows can coexist for staged changes; search only reads the configured model/version.

After configuring the provider, an administrator can index active products and active shops:

```http
POST /api/v1/admin/ai/product-embeddings/reindex?limit=100&offset=0
Authorization: Bearer <admin-token>
```

Use the returned `next_offset` until `remaining_after_batch` is zero. The endpoint returns indexed/unchanged counts, model/version, and paging metadata only. It is admin-only, processes at most 500 products per request, and rolls back a failed batch. Product vectors are not seeded automatically; without indexed rows, `/ai/search` uses fallback.

## API and frontend

`POST /api/v1/ai/search` requires a signed-in `CUSTOMER`. It accepts the legacy chat fields `message`, `conversation`, and `max_products`, plus optional owner-checked `address_id`. It returns the AI chat shape with:

- `retrieval_mode`: `semantic` or `deterministic_fallback`
- `semantic_enabled`
- optional product fields `relevance_score`, `eligible_to_order`, `eligibility_reason`, and `matched_constraints`

`POST /api/v1/ai/chat` remains available with the old response contract. The frontend tries `/ai/search`, then uses `/ai/chat` if the new endpoint is unavailable or the caller cannot use the customer-only route. Its chat labels distinguish semantic results from fallback results.

For an Express follow-up, the frontend sends the ID of the signed-in customer’s default saved address (or first saved address). Only the address ID goes to `/ai/search`; coordinates are read and checked by the backend. If there is no saved coordinate address, the card is marked `LOCATION_REQUIRED`. Checkout still needs the customer to review/confirm the address and order details.

## Existing behavior and fallback

- `/ai/chat` deterministic intent parsing/ranking remains supported and is the fallback when provider settings are blank, indexing has no candidates, or provider/vector work fails.
- The fallback is not described as semantic search.
- The catalog Search page remains deterministic local keyword/category/price/rating filtering.
- `/ai/image-search` remains local palette/color matching. Image semantic search is not implemented.
- Search/recommendation does not create carts, orders, or payments automatically.

## Verification scenarios

Tests cover the requested Vietnamese examples and parsed constraints:

1. “Tôi cần hoa sinh nhật dưới 500k” — birthday + maximum budget.
2. “Tôi muốn hoa sang trọng tặng mẹ” — conversational luxury/mother preference is preserved to the embedding query.
3. “Có hoa màu trắng dưới 300k không?” — white + maximum budget.
4. “Tìm hoa ở Hà Nội giao hôm nay” — Hanoi + local today + backend stock and slot checks.
5. “Tìm hoa 500k giao lúc 17h” — target budget + `17:00-18:00` slot.
6. “Cho tôi mẫu sang hơn” — prior product IDs are retained for follow-up retrieval.
7. “Mẫu thứ 2 giao Express được không?” — prior result position is resolved and Express eligibility is checked against address coordinates, shop radius, slot, capacity, and variant availability.

Automated integration tests insert controlled vectors and verify the real pgvector cosine SQL path and business filters. These synthetic vectors test the retrieval/filtering pipeline, not a hosted model’s Vietnamese semantic quality. Provider adapter tests cover privacy filtering, valid/invalid shape/dimensions, timeout, and image behavior.

## Current limitations

- No real embedding provider is configured in this local `.env`; real model-quality validation and production embeddings remain outstanding. The tested semantic path uses synthetic vectors and is reported as partial until an actual provider is configured and exercised.
- The 1536 dimension is fixed by the current migration/index. A different dimension needs a planned additive migration/index strategy.
- Search reindex is explicit/admin initiated; schedule or hook it into catalog publishing before production use.
- Relevance depends on the configured provider and bilingual/Vietnamese model quality. Exact business constraints and deliverability remain backend-enforced.
- Saved default-address selection is a convenience for recommendation only; checkout must reconfirm the address and all current eligibility.
- This phase adds no collaborative/personalized recommendation model, voice understanding, vision embedding, forecasting, or automatic order placement.
