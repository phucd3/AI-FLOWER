# BL-320 — Thiết kế Kỹ thuật Quỹ Bù Hoàn Cước Platform & Phân Bổ FinancialCase

> **Trạng thái:** **DESIGN ONLY (chưa triển khai migration)** — theo quyết định tạm thời của Owner ngày 19/12/2026. Hiện tại hệ thống giữ nguyên cơ chế chặn an toàn `409 PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT` (`platform_ledger_available: false`) để bảo toàn toàn vẹn tài chính và không tạo số dư, tín dụng hay công nợ giả.

## 1. Bối cảnh và oracle bắt buộc bảo toàn

Với đơn giao nội thành trả trước payOS (`shipping-local-prepaid-v1`):
- Cước gốc: `9.003 VND`.
- Tài trợ ban đầu: `2.000 VND`.
- Cước khách trả: `7.003 VND`.
- Quyền lợi Driver (`driver_entitlement_vnd`): `7.202 VND` (**bất biến**, không được cắt giảm).

| Kịch bản | Hạn mức hoàn không cần bù | Ca chặn & phần thiếu (`shortfall_vnd`) |
|---|---|---|
| Trước khi đảo `1.000 VND` tài trợ | `1.801 VND` | `1.802` → thiếu `1 VND`; `7.003` → thiếu `5.202 VND` |
| Sau khi đảo `1.000 VND` tài trợ | `801 VND` | `802` → thiếu `1 VND`; `7.003` → thiếu `6.202 VND` |
| Hai yêu cầu `401 VND` đồng thời (sau đảo) | Chỉ **1** yêu cầu `201`, yêu cầu còn lại `409` | Tổng `802 > 801` |

## 2. Tại sao chưa thể bật bù hoàn tự động ngay

Cơ sở dữ liệu hiện tại chỉ có `wallets` (ví Customer/Seller/Driver) và `local_shipping_funding_events` (nguồn tài trợ Seller). **Chưa có bảng quỹ tài trợ / sổ cái bù hoàn của Platform (`platform_funding_ledger`).** Theo nguyên tắc kiểm toán nghiệp vụ, không được ghi giảm âm vô căn cứ vào ví Seller, không được tự tạo tín dụng Seller và không được giả định Platform có số dư không giới hạn.

## 3. Thiết kế Schema đề xuất (chờ Owner phê duyệt riêng)

### 3.1. `public.platform_compensation_accounts` (append-only funding pool)
- `id`: `text PRIMARY KEY` (vd. `PLATFORM_FREIGHT_COMPENSATION_V1`)
- `currency`: `text NOT NULL CHECK (currency = 'VND')`
- `status`: `text NOT NULL CHECK (status IN ('ACTIVE', 'FROZEN'))`
- `created_at`: `timestamptz NOT NULL DEFAULT clock_timestamp()`

### 3.2. `public.platform_compensation_events` (immutable append-only ledger)
- `id`: `bigserial PRIMARY KEY`
- `account_id`: `text NOT NULL REFERENCES platform_compensation_accounts(id)`
- `event_type`: `text NOT NULL CHECK (event_type IN ('CAPITAL_INJECTION', 'RESERVE', 'RELEASE', 'CAPTURE'))`
- `amount_vnd`: `bigint NOT NULL CHECK (amount_vnd > 0)` (VND nguyên dương)
- `case_id`: `text NULL REFERENCES financial_cases(id)` (bắt buộc cho `RESERVE`/`RELEASE`/`CAPTURE`)
- `idempotency_key`: `text NOT NULL UNIQUE`
- `evidence_ref`: `text NOT NULL`
- `actor_id`: `integer NOT NULL REFERENCES users(id)`
- `created_at`: `timestamptz NOT NULL DEFAULT clock_timestamp()`
- Trigger `BEFORE UPDATE OR DELETE OR TRUNCATE`: cấm sửa/xóa lịch sử.
- Ràng buộc số dư khả dụng trong cùng transaction dưới `SELECT ... FOR UPDATE` trên dòng account:
  - `cash = sum(CAPITAL_INJECTION) - sum(CAPTURE) >= 0`
  - `held = sum(RESERVE) - sum(RELEASE) - sum(CAPTURE) >= 0`
  - `available = sum(CAPITAL_INJECTION) - sum(RESERVE) + sum(RELEASE) = cash - held >= 0` *(không trừ `CAPTURE` hai lần)*
- Ràng buộc bổ sung ở DB:
  - `CHECK ((event_type = 'CAPITAL_INJECTION' AND case_id IS NULL) OR (event_type <> 'CAPITAL_INJECTION' AND case_id IS NOT NULL))`
  - `UNIQUE (account_id, case_id, event_type) WHERE case_id IS NOT NULL` (mỗi `case_id` tối đa một `RESERVE`, và một terminal `RELEASE` hoặc `CAPTURE`)
  - Trigger kiểm thứ tự vòng đời: cấm `CAPTURE` hoặc `RELEASE` khi chưa có `RESERVE`; cấm `RELEASE` sau `CAPTURE` và ngược lại.

### 3.3. `public.freight_compensation_allocations` (gắn với `FinancialCase`)
- `case_id`: `text PRIMARY KEY REFERENCES financial_cases(id)`
- `parcel_id`: `integer NOT NULL REFERENCES seller_orders(id)`
- `shortfall_vnd`: `bigint NOT NULL CHECK (shortfall_vnd > 0)`
- `responsibility`: `text NOT NULL CHECK (responsibility IN ('PLATFORM', 'SELLER', 'SHARED', 'UNDETERMINED'))`
- `platform_amount_vnd`: `bigint NOT NULL CHECK (platform_amount_vnd >= 0)`
- `seller_amount_vnd`: `bigint NOT NULL CHECK (seller_amount_vnd >= 0)`
- `CHECK (responsibility = 'UNDETERMINED' OR platform_amount_vnd + seller_amount_vnd = shortfall_vnd)` (chỉ cho phép `RESERVE` khi `responsibility <> 'UNDETERMINED'`)
- `CHECK (responsibility <> 'PLATFORM' OR seller_amount_vnd = 0)`
- `CHECK (responsibility <> 'SELLER' OR platform_amount_vnd = 0)`
- `CHECK (responsibility <> 'UNDETERMINED' OR (platform_amount_vnd = 0 AND seller_amount_vnd = 0))` *(cưỡng chế ở mức DB bằng constraint + trigger)*

## 4. Quy tắc giao dịch & kiểm soát đồng thời

1. **Khóa nhất quán (cần rà toàn bộ lock order trước khi triển khai):** `Order FOR UPDATE` → `DeliveryJob FOR UPDATE` (nếu có) → `wallets FOR UPDATE` (sắp xếp theo `user_id`) → `platform_compensation_accounts FOR UPDATE` → `payment_policy.lock_exposure` (nếu có), tránh deadlock với luồng rút tiền/checkout/refund hiện hành.
2. **`PLATFORM`:** Kiểm `available >= shortfall_vnd` từ nguồn `CAPITAL_INJECTION` có chứng từ; ghi `RESERVE` gắn `case_id`.
3. **`SELLER`:** Chỉ giữ chỗ từ số dư khả dụng đã đối soát của Seller (`local_shipping_funding`). Nếu không đủ số dư, **từ chối `409`**, giữ case `PENDING` chờ quyết định Owner — **không tạo nợ tự động**.
4. **`SHARED`:** Giữ chỗ cả hai phần trong **cùng một DB transaction**; nếu một nguồn thiếu → `ROLLBACK` toàn bộ.
5. **`UNDETERMINED`:** Cho phép lưu hồ sơ điều tra, nhưng **cấm `APPROVED`/`APPLIED` và cấm chuyển tiền**.
6. **Phân biệt phê duyệt vs thực chi:** `APPROVED` chỉ giữ chỗ (`RESERVE`). `CAPTURE` chỉ chạy khi chuyển tiền ngân hàng xác minh thành công (`VERIFIED_SUCCEEDED`). Nếu kết quả ngân hàng chưa rõ (`PROCESSING`/`UNKNOWN` — xem BL-317), **giữ nguyên `RESERVE`**, không retry và không `RELEASE`. Chỉ `RELEASE` khi có `FAILED_VERIFIED` + `REJECTED`.

## 5. MIS JSON/CSV & Audit

Tách rõ 4 chỉ số theo nguồn (`PLATFORM` / `SELLER`):
- `compensation_reserved_vnd` (giữ chỗ ròng = `sum(RESERVE) - sum(RELEASE) - sum(CAPTURE)`)
- `compensation_captured_vnd` (đã thực chi = `sum(CAPTURE)`)
- `compensation_released_vnd` (đã giải tỏa = `sum(RELEASE)`)
- `compensation_pending_reconciliation_vnd` (đang giữ chỗ ở trạng thái `PROCESSING` / `UNKNOWN`)

Mọi thao tác yêu cầu quyền Financial Admin, `step-up authentication`, `idempotency_key` và audit log bất biến.

## 6. Kế hoạch Migration & Rollback (chưa chạy)

- Migration additive riêng trên TEST trước (`up.sql` + `down.sql` từ chối xóa nếu đã có dòng sự kiện).
- Chỉ được phép triển khai sau khi Owner duyệt thiết kế, đối soát nguồn vốn Platform thật và hoàn tất kiểm thử PG16 concurrency/idempotency/MIS/RBAC.
