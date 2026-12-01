# AI FLOWER — Commercial migration rehearsal

**PASS trên PostgreSQL 16 disposable. Commercial vẫn BLOCKED.** Baseline `a52312807d97a6578834ed420f06f7ac581498e5` dựng bằng source Git archive. Schema candidate `6a2c62b5a288d0840e9aedc5ab2b94bb478e05cb` giữ nguyên 14 SQL file. Runner/harness mới nằm trên SHA của báo cáo này.

## Manifest

Thứ tự phụ thuộc trong [manifest](../backend/migrations/commercial_p2_manifest.json), dùng chung trong runner và harness.

1. `20261130_cod_failed_advance`.
2. `20261130_inventory_costing_test`.
3. `20261130_inventory_verified_issue`.
4. `20261201_crm_core`.
5. `20261202_crm_campaign_pause`.
6. `20261202_crm_policy_history`.
7. `20261203_commercial_whole_vnd`.
8. `20261203_commercial_voucher_terms`.
9. `20261204_commercial_loyalty_lots`.
10. `20261204_commercial_voucher_funding`.
11. `20261205_commercial_loyalty_refunds`.
12. `20261205_commercial_loyalty_checkout`.
13. `20261205_commercial_voucher_approvals`.
14. `20261205_commercial_single_admin_decision`.

Tồn kho nền có trước xuất thực tế. CRM nền có trước cập nhật chính sách và ledger điểm. Voucher terms có trước funding và approvals. Loyalty refund mở cấu trúc ledger trước snapshot checkout. Điểm và điều khoản/vốn có trước phần kết nối ưu đãi. Single Admin nâng trigger trên hồ sơ tài chính nền.

## Bằng chứng TEST

Chạy `python backend/tests/integration/run_commercial_release.py --reuse-staging --rehearsal` với `COMMERCIAL_TEST_HISTORY_API_IMAGE` build đúng baseline, `COMMERCIAL_TEST_API_IMAGE` build candidate. Docker private/internal, không publish cổng DB/API, pgvector 0.8.7 trên PostgreSQL 16, hai PostgreSQL container và hai media volume riêng. Nguồn seed từ Backend cũ có provenance TEST. Chỉ dùng địa chỉ, người dùng, chứng từ, khoản tiền và payload tổng hợp.

| Hạng mục | Nguồn → restore → sau 14 migration |
| --- | --- |
| Checkpoint | pg_dump custom, media tar và SHA-256. Fernet xác thực mã hóa checkpoint TEST, chỉ ciphertext ghi vào thư mục tạm. Xác thực bản mã và plaintext digest khi restore. Nguồn tách khỏi mạng của đích. |
| Schema và quyền | schema dump khớp sau restore, gồm owner/ACL. Chỉ chuẩn hóa cast ARRAY văn bản của CHECK và nonce pg_dump. 71 bảng, 44 sequence khớp fingerprint, last_value và is_called. |
| Order/Payment | 3 đơn, tổng đơn và payment đều 3.300đ. Giữ voucher cũ, các trường lịch sử và dữ liệu COD. |
| Ví, ledger, quyết toán | Tổng cột balance ví 9.000đ, 5 bút toán. Credit quyết toán 950đ, hoàn tiền hàng 100đ. Hash từng dòng lịch sử khớp. |
| Tồn kho và media | Khả dụng 7, 1 voucher redemption và 1 chứng từ giao. Hash media khớp, đường dẫn ảnh công khai và chứng từ riêng giải được tại cùng mount. |
| Đặc quyền | Runtime bị PostgreSQL từ chối CREATE TABLE. Cả binary baseline dựng lại và candidate qua check-schema trên clone nâng cấp. Candidate đi qua lifespan và trả readiness 200. |

- **Lỗi giữa chừng.** Tạo xung đột DDL ở câu CREATE thứ hai của bước 3. Journal vẫn 2/14, CREATE đầu của bước 3 bị rollback. Sau khi bỏ vật cản TEST, resume từ bước 3 lên 14/14 và chạy lại không áp thêm. Session thứ hai bị khóa advisory chặn. Yêu cầu provenance LIVE bị runner từ chối.
- **Rollback.** Sau khi đủ 14 bước, trước phát sinh dữ liệu P2, down 14 bước một transaction. Schema/fingerprint legacy khớp nguồn, rồi up lại đạt. Sau khi thêm đơn fixture money_version=1, down bị chặn tại guard tiền, cả batch down rollback nên journal 14/14 và tab tài trợ vẫn còn. Ledger không đổi. Candidate recovery khởi động với readiness 503.
- **Callback.** payOS ký payload fixture trước khi gửi vào endpoint thật trên loopback, không gọi provider. Recovery trả 503 và Retry-After 60, chưa tạo receipt. Khi mở thử trong mạng internal, replay hai lần trả 204, đúng 1 receipt REVIEW, payment vẫn PENDING và ledger không đổi. Đây là ca callback quá hạn. Ca ghi có hợp lệ và cạnh tranh đã có trong job payOS PostgreSQL, không dùng tính chất của ca late để suy ra mọi callback.

## Quy trình vận hành cần duyệt

1. Owner xác nhận cả hai service, SHA/image digest, quyền DBA và người quyết định, auto-deploy/cron, không có phiên ghi ngoài. Chốt thời gian, RPO/RTO, dung lượng, chứng thư/off-host, quyền giải mã và hành động đối với khoản mở.
2. Drain tạo link/checkout mới và xử lý COD/đơn/hoàn/rút đang mở, ghi watermark provider và DB. Chốt retry/giữ sự kiện, đối soát link, attempt, số tiền/chứng từ và mã giao dịch. Browser return chỉ là điều hướng. Trong maintenance chỉ tiếp nhận theo hợp đồng rõ ràng, không trả ACK thành công khi nghiệp vụ chưa được lưu bền.
3. Sau phê duyệt độc lập, khóa nguồn ghi và worker, kiểm maintenance active, health 200, readiness 503, callback 503, và DBA xác nhận mọi writer đã dừng. Checkpoint DB/media cùng khoảng freeze với role backup đã duyệt, xác minh hash, archive mã hóa tại nguồn, thu hồi quyền role tạm. Bộ Commercial thật hiện dùng CMS theo runbook. Fernet trong harness là bằng chứng TEST, không thay thế diễn tập CMS/kho khóa thực.
4. Restore độc lập, so schema/ownership/ACL/sequence/ledger/media/checksum, diễn tập đúng manifest, smoke bằng image pin và replay kiểm soát. Runner này **chỉ nhận TEST và recovery**, xác minh DSN/role owner tối thiểu, PG16/vector 0.8.7, schema nền, journal hash và manifest revision. Mỗi up commit cùng journal với lock timeout 5s, statement timeout 60s. Down áp đảo thứ tự, một transaction. Lệnh `python -m app.commercial_p2_migration {status,up,down} --baseline <SHA> --schema-revision <SHA>` là công cụ diễn tập trên job riêng, không gắn vào bootstrap. Đối với execution LIVE, Owner/DBA duyệt riêng runner/lệnh cùng manifest, so baseline và timeout từ clone thật.
5. Dừng nếu sai đích, còn writer/callback chưa có phương án, lệch hash/ACL/ledger, thất bại DDL, vượt dung lượng/thời gian hoặc smoke lỗi. So journal trước resume, không tự chạy lại thủ công bước đã commit. Nếu đã có lịch sử mới, giữ schema, dùng recovery hoặc sửa tiến. Bản cũ chỉ phục vụ recovery sau khi xác minh tương thích. Restore checkpoint xuống LIVE là quyết định riêng, cần đối chiếu delta sau mốc trước khi cho ghi.
6. Backup/restore Commercial hiện tại, quyền Owner/DBA, trạng thái provider và phê duyệt vận hành còn thiếu. Các thời gian/tổng trong TEST không đại diện tải hoặc RPO/RTO Commercial.

## File thay đổi

- `backend/app/commercial_p2_migration.py` và `backend/migrations/commercial_p2_manifest.json`.
- `backend/tests/integration/run_commercial_release.py`, `commercial_checkpoint_rehearsal.py`, `commercial_history_rehearsal.py`.
- `.github/workflows/checkout-address-release-regression.yml` thêm bước rehearsal.
- Báo cáo này. Tham chiếu [Deployment runbook](DEPLOYMENT_RUNBOOK.md), [Business logic audit](../BUSINESS_LOGIC_AUDIT.md) và preflight local `COMMERCIAL_RELEASE_PREFLIGHT.md`.
