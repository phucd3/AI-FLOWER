# W06 — Migration, backup và rollback

**W06 PASS trên TEST.** **W07 deploy BLOCKED** trong phạm vi phát hành. **LEGAL/PAYMENT-PROVIDER BLOCKED** tiếp tục áp dụng với tiền thật. W07 hiện là kế hoạch.

- Nhánh `codex/w06-migration-rollback-test`. Checkpoint `codex/w05-commercial-rc-checkpoint` = `efccb82163a683180103b74d6dd92e491511322c`, bao gồm SHA W05 nghiệm thu `70ccb12`. SHA nghiệm thu `b3551df05cfd0d2ba6b5a069e9414ef2cd2b80f1`. Commit báo cáo được tách riêng. Worktree bàn giao sạch.
- Nguồn là fixture mới từ image baseline `a523128` đã có cục bộ. Đích PostgreSQL 16/pgvector nằm trong Docker internal network hoặc network none, không publish cổng. JWT, OTP, proxy secret và credential DB sinh riêng cho lượt TEST. PayOS dùng chữ ký và mã giao dịch fixture, các kết nối ra ngoài bị chặn ở network. Academic và Railway LIVE nằm ngoài thao tác.
- **Restore LIVE, media 47/47 và #4–#6 chưa được nghiệm thu trong W06.** Không sử dụng checkpoint chứa dữ liệu LIVE. Receipt #6 APPLIED 292.000đ và refund PENDING là thông tin bàn giao, chưa được đối chiếu lại. Receipt 1.100đ dùng dưới đây là fixture riêng.

## A · Manifest và tương thích

| Thứ tự | Migration | Phụ thuộc thực tế | Phạm vi DDL |
|---|---|---|---|
| 0 | Commercial P2 hiện hành, 14 bước theo manifest | Bootstrap đúng `a523128`, provenance TEST | Giữ nguyên 28 SQL và revision schema `6a2c62b`. Đối chiếu tên và digest của đủ 14 journal entry |
| 1 | `20261205_wallet_policy_test` | Wallet funding, receipt, User và role chuẩn | Policy/risk limits, index và trigger bất biến. Thay CHECK của khoản nạp, giữ kiểu tiền nguyên và các hàng lịch sử |
| 2 | `20261205_financial_ledger_w03_test` | Policy W02, order, payment, case, ví và receipt | Ledger, custody, consent, chứng từ. Khóa ngoại và quyền INSERT giới hạn |
| 3 | `20261205_finance_ui_w04_test` | Ledger W03, vốn Seller và Driver/COD | Hồ sơ hoàn theo nguồn, mở rộng CHECK event, ràng buộc duyệt |
| 4 | `20261205_financial_closure_w041_test` | Hồ sơ hoàn W04, attempt và receipt | Chứng từ thụ hưởng, consent, REVIEW, phạm vi quyền theo cột |
| 5 | `20261205_financial_sources_w05_test` | W04.1, Driver earning/job và COD | Chứng từ phí, thu thừa, consent, thêm `movement_ref`, mở rộng CHECK event/refund |

W01 là thiết kế nên không có SQL. Năm migration W02–W05 chỉ áp dụng cho database tên `flower_w02_…` có provenance TEST. Khi đem bản restore 14/14 vào rehearsal, chỉ chọn tên database cô lập đáp ứng guard, giữ nguyên provenance đã có. W07 không thể dùng các SQL này làm migration LIVE. [Manifest Commercial P2](../backend/migrations/commercial_p2_manifest.json) · [Runner TEST W06](../backend/tests/integration/commercial_wallet_restore_w06.py)

SHA-256 năm cặp SQL theo UTF-8 với newline LF. Dòng `W06_MANIFEST` trong log chứa cả SHA của 28 file P2; journal P2 dùng SHA của cặp nội dung bên trong BEGIN/COMMIT.

```text
                                         UP                                                                DOWN
20261205_wallet_policy_test              4084c2fe7555a02ee29a033598248f42e6b6cc0f03e976a7fa0131aa0b4c8971  478c9cb1850e2c4828d6b80f9379b996662262a646be2554509db96f21ffccfb
20261205_financial_ledger_w03_test       307a242e52470e9d789f7495bb22340b9e9d5e0466dd4f63cb42a085fdc55a7b  ff7f4b3d0223201067cfc936b06da3fd83b805b8ad14f56cb1fedfc6b7241cf8
20261205_finance_ui_w04_test             2102a52405c9fdc89c4c999bc06e2c2276b97abeea268a05b3679c6b5a0cef3f  b6c8700f3ea4ab5db32bb796db964977039cc4cb0c65d3b800ce4b30c5b75b37
20261205_financial_closure_w041_test     f0694a2ffb2d0a740e6dfa5a1fffd4abf8d2d73572e2c19a1803caca8739b618  3504cff46cf0d2e80545a33b3101b8040317ca0669e03a1eb224ae712ee4e800
20261205_financial_sources_w05_test      403603ec045fa1007cfac6e7747b4ce20278019ace2cec4e98bddb94836cf7cf  88f5b876148fb2552441f0ae8fe04eae187dc6ed05d2284e45a7de4f236b10bd
```

## B–D · Checkpoint, restore và đối chiếu

- **PASS** P2 xuất phát từ a523128 có fixture Wallet, COD, payOS, voucher, tồn, giao nhận và hoàn tiền. Restore độc lập dump/media mã hóa đã so 71 bảng, 44 sequence, schema, ownership và ACL. Migration P2 thử xung đột ở bước 3, rollback transaction rồi tiếp tục. Journal cuối 14/14 đạt.
- **PASS** Checkpoint tiếp theo được chụp sau P2 khi không có runtime ghi. DB dump và tar media được mã hóa Fernet. Kiểm SHA-256 ciphertext trước giải mã, kiểm SHA-256 plaintext trước khi restore. PostgreSQL đích khác system identifier. DB/media riêng và không có đường tới LIVE. Dữ liệu fixture và khóa dùng một lần được dọn sau chạy.
- **PASS** W02–W05 trên clone đã restore. So 95 projection lịch sử, sequence, grants, FK và constraint. W02 thêm ba cột policy nullable vào khoản nạp; khi so sánh chỉ loại ba trường mới khỏi projection và giữ toàn bộ cột lịch sử. W03–W05 thêm cấu trúc và nới tập giá trị event/refund nguồn có kiểm soát. Runtime không tạo bảng hoặc ghi nguồn chứng từ. W05 thất bại ở CREATE thứ hai, giữ 4/5, CREATE thứ nhất bị rollback. Sau gỡ xung đột, chạy đúng một bước còn lại và lần tiếp theo giữ 5/5.
- **PASS** Trước/sau W02–W05, Customer 9.000đ, Seller 0đ, tổng đơn và tổng Payment đều 3.300đ, ledger lịch sử 5 dòng, receipt 1, refund 1, Seller settlement 950đ, COD 2 sự kiện, tồn 7, 2 chuyến và 1 lượt voucher. Fixture baseline không có phát sinh vốn Seller, thu nhập Driver hoặc loyalty; các nhóm có số dư được đối soát ở regression W03–W05 sau migration trên fixture nghiệp vụ riêng. Không áp số dư vào nhóm vốn/thu nhập khi thiếu chứng từ.

## E–F · Hồi quy và phục hồi

- **PASS** Sau migration, chạy lại W02 10 nhóm và ma trận W03–W05 gồm 14, 8, 4 và 7 nhóm. Playwright 1/1 kết nối FastAPI và PostgreSQL mới đã restore từ checkpoint W05 mã hóa, đối chiếu từng dòng ledger và từng ví trước khi mở API. Bốn vai trò tại 1440px và 360px. Mỗi lần nạp mock, checkout, hoàn Customer/Seller/Driver, duyệt độc lập, gửi lặp và lỗi trước/sau commit đều được kiểm tra. Voucher/loyalty đồng tài trợ, hoàn từng phần và nhiều kiện đạt ở PostgreSQL trong cùng lượt. Báo cáo nghĩa vụ cuối browser không có lỗi đối soát. Đã chạy W04 browser 1/1, 358 pytest, 94 frontend test, build Vite Commercial và Academic. Không chạy CI từ xa. [Ảnh fixture](../../w06-evidence/w05-admin-1440.png)
- **PASS** Backend rollback `da92eaa` chạy Demo Read-Only với schema W đã nâng, đăng nhập đủ bốn vai trò. Trước restore, recovery chặn API ghi và callback (503 cùng Retry-After), kiểm hai tác vụ worker dừng. Một DOWN có dữ liệu REVIEW bị từ chối và rollback nguyên tử, journal giữ 5/5. Sau restore forward, schema, projection, sequence, ledger và SHA-256 media khớp. Giữ một receipt mock đến sau checkpoint cũ ở REVIEW; replay vẫn còn một receipt, thay đổi số dư 0đ. Không phục hồi đè nguồn.
- **Số đo TEST** · Restore checkpoint ngay sau P2 và đối soát trong **5,855 giây**. Tuổi checkpoint trước khi đóng ghi **37,438 giây** (khoảng cần đối soát nếu quay về bản cũ). **RTO forward 26,492 giây**, từ khi xác nhận freeze tới đối soát, đăng nhập và replay đạt trên đích mới. **RPO về giao dịch trong ca forward bằng 0** vì giữ đủ 1/1 receipt sau checkpoint và toàn bộ bút toán được kiểm. RPO/RTO Railway LIVE chưa đo.
- **SHA-256** · DB ciphertext sau P2 `085586e13b6de785b1065143b5e6814d56e90cd419d5602cbdbb003c458b271a`, DB ciphertext forward `22cbb2c164596622f345a0706c24bbecec5ef3a5b28f089ed5644fa47f85a0fa`. SHA-256 tar media trước/sau `72dd29ea140c9ed07d6e3dc4b39b6277f51797ea6bc70dac8db2c030debb553e`. Log lưu đủ SHA plaintext và ciphertext của từng thành phần. SHA-256 checkpoint riêng cho Browser `513bb8ccc059dc1c49a2b790902cd92585865c3bcbdf2ed1d5d8a5ee071ef3e1`.

Lệnh chính, chạy ở repo với các image đã tồn tại cục bộ

```powershell
$env:COMMERCIAL_TEST_HISTORY_API_IMAGE = 'ai-flower-commercial-api:baseline-a523128'
$env:COMMERCIAL_TEST_API_IMAGE = 'ghcr.io/phucd3/ai-flower-demo-backend@sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf'
python -B backend/tests/integration/run_commercial_release.py --reuse-staging --rehearsal --wallet-rehearsal
pwsh -NoProfile -File backend/tests/integration/run_wallet_policy_w02.ps1
pwsh -NoProfile -File backend/tests/integration/run_wallet_policy_w02.ps1 -W06Browser
```

Frontend dùng `node --test test/*.test.js`, suite `e2e/finance-w04.mjs`, và hai build Vite với profile Commercial/Academic. Backend pytest dùng nhóm Demo, provider/payOS, loyalty, voucher, phê duyệt, validation, upload và chính sách security gate như W05. [Lệnh pytest W05](W05_COMMERCIAL_RC_ACCEPTANCE.md) · [Lượt nghiệm thu W06](../../w06-evidence/w06-rehearsal.log) · [Browser sau restore](../../w06-evidence/w06-restored-browser.log)

## G · Runbook W07 · Kế hoạch

1. Chốt candidate SHA, CI đủ cổng bắt buộc, SBOM và security scan cho đúng image Backend/Frontend. Xác minh anonymous pull, digest, platform, config, layer và revision. Chọn hai digest bất biến, tắt auto-update. Ghim lại digest cặp rollback đã nghiệm thu. Smoke W06 dùng Backend cũ `da92eaa`; chưa có cặp artifact W07 được kiểm định. Cặp dự phòng có revision `da92eaa` trong metadata local, Backend `sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf` và Frontend `sha256:f559a6a8281a609dd3e579e7784c13e56e2eda8fb2c43e46a49b2d222cefe0e2`.
2. Chủ dự án duyệt cửa sổ và freeze ingress toàn bộ luồng ghi, gồm origin Backend, callback, worker và các job. Đặt `RECOVERY_MODE=true` và probe /health 200, /ready 503, callback 503 kèm Retry-After. Chốt watermark/receipt tồn và danh sách writer bằng metadata có thẩm quyền.
3. Checkpoint DB/media cùng cửa sổ freeze. Mã hóa, SHA-256, restore sang đích độc lập đã được phép, đối chiếu journal 14/14, ledger, ACL, sequence, 47 media và #4–#6. Đo RPO/RTO tại đích. Dừng nếu còn receipt hoặc nghĩa vụ không thể giải thích.
4. Ưu tiên Demo Read-Only với schema 14/14 nếu candidate chính thức đạt tương thích và bỏ qua wallet overlay. Nếu candidate cần schema bổ sung, phải có migration LIVE viết riêng và phê duyệt; giữ nguyên mọi guard TEST. Chỉ job migrator riêng ghim manifest và digest có quyền DDL, một replica/không retry tự động. Đối chiếu journal, thu hồi DSN/LOGIN và phiên sau tác vụ, giữ nhật ký.
5. Ghim hai image vào service hiện hữu. Kiểm metadata digest và health/readiness, bundle, domain, media, private QA bốn vai trò. Bật Demo Read-Only trước khi thoát recovery. Khóa public checkout, payOS checkout, nạp, chi ví, rút, hoàn, quyết toán và payout; kiểm cả ingress backend, callback, worker và đường ghi API. Không mở ghi để smoke.
6. Khi lỗi chỉ ở app, giữ ingress hold và quay về cặp digest đã xác minh với cấu hình an toàn. Kiểm Railway rollback có thể phục hồi Variables cũ. Khi cần phục hồi dữ liệu, giữ nguyên volume nguồn, dùng checkpoint DB/media cùng mốc trên đích mới, đối chiếu delta và replay idempotent theo chứng từ. Nếu có tiền phát sinh sau checkpoint, giữ phiên bản tương thích hoặc sửa tiến; tránh down làm mất lịch sử.

Điều kiện gỡ BLOCKED gồm checkpoint LIVE được phép dùng và khôi phục đã đối soát, hợp đồng schema W07 được phê duyệt, cặp artifact và CI đúng SHA, và phê duyệt vận hành. [Runbook dự án](DEPLOYMENT_RUNBOOK.md)
