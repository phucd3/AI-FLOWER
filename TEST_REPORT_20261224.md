# Test report — 2026-12-24

## Executed on the main worktree

- Frontend: `node --test test/*.test.js` — 68 passed, 0 failed, 0 skipped.
- Frontend: `npm run build` — successful. Vite reported one 501.74 kB minified JS chunk warning; not treated as a blocker for this source deadline.
- Backend auth/payment/provider/MoMo/inventory targeted suite — 79 passed; 11 Python `datetime.utcnow()` deprecation warnings.
- Backend payOS/provider suite — 52 passed, 8 skipped. All 8 skips require a disposable PostgreSQL target; no PostgreSQL integration result is claimed.
- COD, wallet cancellation/refund, checkout reservation and PayOS reservation targeted tests — 7 passed.

## Not verified

- The later direct-cod candidate tree was not built or executed on this host.
- PostgreSQL 16 + pgvector, eight skipped payOS DB cases, webhook/reconciliation concurrency and one-time stock/voucher release remain unverified.
- Browser E2E, AI image-search end-to-end, four-role real UI and accessibility remain unverified.
- No TEST or LIVE API was called. Protected TEST Error 1033 remains unexplained. The Security Hold remains in force.
- The source handoff has no integrated candidate SHA, cloud runner provenance, secret/dependency scan receipt or production certification.

A skipped test is not a pass. This report is limited to the commands and worktree named above.

## Kiểm tra khi đóng gói ngày 25/12/2026 ICT

- Protected TEST trả HTTP 530 và Error 1033 cho các yêu cầu HTTPS ẩn danh đã gửi. Chi tiết và phạm vi kiểm ở [WEBSITE_STATUS.md](docs/WEBSITE_STATUS.md).
- `git apply --stat` đọc được patch worktree chính gồm 51 đường dẫn. Chưa áp dụng patch vào candidate.
- Kiểm tính toàn vẹn ZIP và hash từng tệp là kiểm tra đóng gói. Build, E2E và các test PostgreSQL còn chờ trên môi trường độc lập.
- Frontend có npm lockfile và Dockerfile dùng `npm ci`. Một số dependency backend chưa ghim phiên bản đầy đủ nên chưa xác nhận khả năng tái lập build từ ZIP.
- Các con số PASS ở trên thuộc lần chạy đã ghi nhận trên worktree chính. Các nhóm có thể trùng ca và không được cộng dồn để chứng nhận ZIP.
