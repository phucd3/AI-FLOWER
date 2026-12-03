# AI FLOWER · QA-11 · Nghiệm thu hệ thống

## Ứng viên và môi trường

- Nhánh `codex/qa-11-final-acceptance-test` bắt đầu từ `08faf32e586781cb495895bb5b24c230ab37fe72`, có ancestry QA-00–10. Dùng full SHA ở trường `head_sha` của [CI QA-11](https://github.com/phucd3/AI-FLOWER/actions/workflows/checkout-address-release-regression.yml?query=branch%3Acodex%2Fqa-11-final-acceptance-test) để định danh ứng viên. Khi đọc local, `git rev-parse HEAD` trả SHA của bản đang mở.
- Schema revision `6a2c62b5a288d0840e9aedc5ab2b94bb478e05cb`. [Manifest](../backend/migrations/commercial_p2_manifest.json) có 14 cặp SQL với checksum giữ nguyên. Baseline lịch sử dùng Git archive `a523128`. RC `fceaba7` là mốc đối chiếu lịch sử, thiếu BL-050.
- `AGENTS.md` và `docs/DEVELOPMENT_ACCEPTANCE.md` được đọc từ checkout local `C:/AI-FLOWER`. Cả hai chưa được Git theo dõi trên baseline. Worktree QA-11 dùng bản hướng dẫn đó.
- TEST dùng PostgreSQL 16/pgvector disposable, Caddy 2.11 Alpine, Backend Python 3.12, Vite/Chromium. Image ID, distro, UID mặc định, package runtime, SBOM npm và kết quả audit theo từng SHA nằm trong artifact `qa10-dependency-evidence` của ứng viên. Baseline QA-10 xác nhận Debian 13.8, Alpine 3.24.4, React Router 7.18.5 và pip 26.2. CVE của package hệ điều hành chưa được quét.
- TEST gắn provenance TEST. Email, OAuth, VIETMAP và payOS trong browser dùng fixture hoặc chữ ký synthetic. Kết quả AI chỉ chứng minh xử lý dữ liệu, fallback, giới hạn phạm vi và UI. Chất lượng nội dung và thời gian tích hợp thật là NOT_CHECKED. Academic đi qua chính sách và môi trường riêng. Commercial là BLOCKED. Không gán VERIFIED_LIVE trong đợt này.

## Ma trận lỗi và hồi quy

Các nhóm dưới đây ánh xạ BL-001–076 theo [sổ bằng chứng](../BUSINESS_LOGIC_AUDIT.md) và [CI QA-10](https://github.com/phucd3/AI-FLOWER/actions/runs/46933002507). TESTED áp dụng cho tình huống đã chứng minh. Bằng chứng ứng viên QA-11 nằm ở các job đúng SHA, xem tên bước trong bảng. IMPLEMENTED là có mã nguồn và đang chờ test phù hợp. FAILED là một phép kiểm có lỗi ghi nhận. BLOCKED là thiếu điều kiện bắt buộc. NOT_CHECKED là chưa thực hiện phép kiểm.

| BL | Test hoặc fixture chính | Bằng chứng baseline |
| --- | --- | --- |
| 001–004, 006–007, 010–011 | `test_checkout_regression_offline.py`, `test_payos_checkout.py`, kiểm giá, VND, quota và race | Backend unit, PG16 payOS/voucher, TESTED |
| 005, 008–009 | `single_admin_costing_smoke.py`, `test_crm_mis_qa09.py`, ca CRM policy và ticket SLA | PG16/Browser Commercial, TESTED |
| 012–013, 020, 022 | `test_loyalty_checkout.py`, `probe_loyalty`, `commercial-release.mjs` | Ledger điểm, COD chờ duyệt và sau khi duyệt, TESTED |
| 014–016 | `test_seller_finance_calendar.py`, `single_admin_costing_smoke.py` | COD có hoàn, Single Admin, payOS có chứng từ, TESTED |
| 017–019, 021 | `test_commercial_voucher_adjustments.py`, probe voucher trong `single_admin_costing_smoke.py` | Phân bổ, giới hạn điều chỉnh, tương thích Backend cũ, TESTED |
| 023–025 | `checkFinanceWallet`, `test_contact_validation.py`, ca người nhận từ địa chỉ lưu | Backend unit, Browser Commercial, TESTED |
| 026–028 | `test_password_policy.py`, `prove_password_recovery`, `auth-qa02.mjs` | Hợp đồng tài khoản, OTP, thời gian chờ, TESTED |
| 029–033 | `test_storefront_qa03.py`, `storefront-qa03.mjs` | Mua ngay, tìm kiếm, đánh giá, ẩn sản phẩm, TESTED |
| 034–037 | `test_checkout_qa04.py`, `checkout-qa04.mjs` | Dữ liệu giỏ, mất phản hồi, đường tiếp tục, TESTED |
| 038–042 | `test_seller_inventory_qa05.py`, `prove_seller_inventory`, `seller-qa05.mjs` | Khóa kho, ORM cũ và replay, TESTED |
| 043–047 | `test_driver_qa06.py`, `driver_qa06_fixture.py`, `driver-qa06.mjs` | GPS, OTP, ảnh, trạng thái chuyển, TESTED |
| 048–055 | `test_single_admin_finance.py`, `finance_qa07_fixture.py`, `finance-qa07-postgres.mjs` | Step-up, PAYOS_INTENT, chứng từ, bảo lưu tiền chờ xác minh, TESTED |
| 056–061 | `test_messaging_qa08.py`, `test_messaging_postgres.py`, `ui-ux-qa08.mjs` | Tin nhắn, báo giá, theo dõi đơn, kiểm hồi quy giao diện, TESTED |
| 062–070 | `test_crm_mis_qa09.py`, `test_crm_ai_postgres.py`, `crm-mis-ai-qa09.mjs` | Phạm vi shop, snapshot/report, ticket, AI fallback, TESTED |
| 071–076 | `test_storefront_qa10.py`, `test_catalog_qa10_postgres.py`, `storefront-qa10.mjs` | Ingress, Caddy, JS, dependency, tìm kiếm và bàn phím, TESTED |
| 077 | `storefront-qa10.mjs` và axe-core 4.14.1 trên Vite build | Tương phản, heading và landmark trên Home/Seller/Driver |

11 skip trong Backend QA-10 do fixture `pg` của `test_payos_checkout.py` cần PostgreSQL disposable. Bảy ca độc lập và bốn biến thể stale routing chạy khi bật target. Job `PostgreSQL 16 payOS and voucher concurrency` có 33 PASS ở baseline. QA-11 in lý do skip bằng `-rs` để kiểm lại.

## Phạm vi E2E và quyền

| Luồng hoặc chủ thể | Bằng chứng và giới hạn |
| --- | --- |
| Guest, Customer ACTIVE | `commercial-release.mjs`: đăng ký, OTP, giỏ, checkout, ví, lịch giao, theo dõi, ticket, quyền sở hữu, thay phiên. AI và tìm kiếm theo fixture. |
| Seller ACTIVE | `seller-qa05.mjs`, `prove_seller_inventory`: danh mục, lô, tồn giữ, đơn, ví, CRM theo shop. `test_crm_mis_qa09.py` kiểm cách ly báo cáo theo shop. |
| Driver ACTIVE | `driver-qa06.mjs`, `driver_qa06_fixture.py`: GPS, OTP, ảnh, COD, ví, nhận/giao hàng. Quyền sở hữu ảnh và kiện theo fixture. |
| Admin ACTIVE | `finance-qa07-postgres.mjs`, `commercial-release.mjs`: duyệt Seller/Driver, đối soát COD, rút tiền, hoàn tiền, quyền chứng từ, step-up Single Admin, PAYOS_INTENT và các thao tác CRM/MIS. |
| PENDING_REVIEW | Browser Commercial đăng ký Seller/Driver, đọc trạng thái rồi từ chối endpoint nghiệp vụ trước duyệt. Không suy rộng sang mọi API. |
| LOCKED, phiên hết hạn, chủ dữ liệu | Probe QA-11 trên clone restore kiểm ví từ cookie hết hạn và phiên đã bị khóa. GET lịch sử từ chủ sở hữu, Guest và hai vai trò khác. Logout và thay thế phiên có E2E baseline. Chưa bao phủ mọi trạng thái/tài nguyên nhạy cảm. |
| PostgreSQL restore có lịch sử | Bước `Commercial migration from populated baseline and encrypted restore` kiểm DB/media, checksum, schema/sequence/ACL/owner, 14 up/down/up, khóa, lỗi bước giữa, bỏ chạy lại bước đã commit, recovery và callback replay. Probe QA-11 chạy API đọc cũ, upload/validation, checkout mới, replay và hủy trên chính clone. |
| Tổ hợp chưa nghiệm thu | Một luồng đa shop kết hợp toàn bộ loại voucher, loyalty, giá vốn và nhiều lần trả hàng trên clone nâng cấp, đối chiếu as-of lịch sử, kiểm quyền riêng cho mọi tài nguyên tài chính và dữ liệu AI. NOT_CHECKED. |

## Số đối chiếu

| Fixture và chỉ tiêu | Expected | Actual và nơi kiểm |
| --- | --- | --- |
| Clone có ba đơn Wallet/COD/payOS cũ | 3 × 1.100 VND, tiền và chứng từ cũ giữ nguyên | `commercial_checkpoint_rehearsal.py` đối chiếu hash lịch sử. Probe đọc qua API trước/sau thao tác mới. |
| Checkout Wallet mới trên clone | Hàng 180.000 + giao 9.000 = 189.000 VND. Một Order, một kiện, một dòng. Replay giữ ID. | Assert trên API, Order, SellerOrder, OrderItem, Payment và provenance. Dòng `QA11 VND expected=actual` chỉ in sau khi khớp. |
| Wallet/cancel trên clone | 259.000 → 70.000 → 259.000 VND. Một debit, một refund. Tồn khả dụng lô 7 → 6 → 7. | Assert bảng ví, ledger theo đơn và lô. Seller hủy bị từ chối, hủy lặp không hoàn lần hai. |
| MIS hai shop, fixture QA-09 | 1 đơn/2 kiện. GMV/AOV 150.000, thu ngoài ví 163.500, hoàn 12.000, phí giao 15.000, chi đã xác minh 7.000, Seller quyết toán 95.000, hoa hồng 5.000, lãi gộp 8.000 → 5.500 VND, SLA 1/2. | Giá trị khớp trong `test_financial_mis_reconciles_settled_shop_rows_and_enforces_seller_scope`. Cộng CSV, kỳ và dòng shop cùng fixture. |
| Loyalty, voucher và giá vốn | Báo cáo giữ null nếu thiếu dữ liệu. Quota, hoàn nhiều lần và điều chỉnh nguồn tài trợ theo snapshot. | `probe_loyalty`, unit voucher/giá vốn và hồi quy PG riêng. Chưa có một bảng expected/actual kết hợp đủ các luồng này. |

MIS Seller CRM tiếp tục tuân theo quy tắc cước hiện có. Owner chưa chốt thay đổi. Báo cáo dùng trạng thái hiện tại tại thời điểm chạy. As-of lịch sử chưa được nghiệm thu.

## Bảo mật, UX và hiệu năng

- Caddy tiếp tục noindex trên TEST, HTTP 404 cho URL lạ, cache tài nguyên băm, giới hạn upload hợp lệ theo loại. BL-071/072 có probe POST ảnh Seller hợp lệ và vượt giới hạn, cùng dữ liệu validation tài chính synthetic. Chứng từ vẫn được đọc theo API có quyền.
- BL-077 kiểm axe-core 4.14.1 trên các fixture Home, Seller, Driver, ở 320/390/1440 px. E2E tiếp tục kiểm skip link, CTA nghiệp vụ và các viewport hiện hữu. Font 200%, toàn bộ dialog/form, tương phản các trạng thái bổ sung và WCAG 2.2 AA toàn hệ thống còn NOT_CHECKED.
- Benchmark `QA10 CATALOG` và `QA11 CATALOG` dùng PostgreSQL TEST với 1.000/10.000 sản phẩm, hai biến thể/lô mỗi sản phẩm, 5 lượt tuần tự mỗi phép đo. Ghi p50/p95, SELECT và byte JSON tạo từ kết quả trả về. Mục rộng thử từ khóa trống và khớp nhiều sản phẩm. Đây là phép đo gọi backend trực tiếp kèm serialize. HTTP và tải đồng thời NOT_CHECKED. Không thêm index, SSR hoặc sitemap.
- Các quyết định còn mở gồm UID và ACL volume, hạn mức rate/resource, cảnh báo lịch sử và định nghĩa cước Seller CRM. Quét CVE hệ điều hành, tương thích provider thật, Web Vitals và phủ toàn bộ CTA còn NOT_CHECKED.

## Go/No-Go

**TEST** dùng ba job success trên đúng `head_sha`, cùng log `PASS QA11 upgraded clone` và kiểm UI đã sửa, để xác nhận ứng viên trong phạm vi đã thử. Cổng RC giữ mở cho các tổ hợp tài chính và ma trận quyền nêu trên nếu chúng là tiêu chí chặn. Mọi P0/P1 còn tái hiện phải được xử lý trước khi chốt RC.

**Commercial NO-GO / BLOCKED.** Kiểm metadata Railway trước push xác nhận các service Git nhìn thấy trỏ nhánh khác. Cần Owner/DBA xác minh lại hạ tầng và toàn bộ nguồn ghi ngay trước cửa sổ. Những việc bắt buộc:

1. Đối chiếu SHA, image digest và bundle đang chạy. Xác minh auto-deploy, cron, worker, API writer, webhook/callback và các giao dịch đang mở. So hồ sơ chi PROCESSING trước BL-050 với sao kê/provider. Giữ khóa chi khi chưa xác minh kết quả.
2. Owner/DBA xác nhận quyền backup/migrator, CMS, khả năng giải mã độc lập và lưu checkpoint ngoài volume. Tạm ngừng ghi theo cửa sổ đã duyệt và lấy DB/media mã hóa cùng mốc, kèm hash, watermark và metadata.
3. Restore độc lập đúng PostgreSQL/pgvector, kiểm checksum, schema, owner/ACL, sequence, ledger, dữ liệu và media. Diễn tập migration/ứng dụng trên bản restore đó. Xác nhận execution LIVE riêng và giữ guard TEST của runner.
4. Chốt RPO/RTO, điều kiện dừng và đường replay callback. Dừng khi sai đích, thiếu checkpoint/giải mã, còn writer, chưa xác minh chi, lệch ledger/media hoặc lỗi probe. Khi đã có lịch sử P2, giữ schema, chạy recovery/read-only và sửa tiến bằng ứng viên tương thích. Chỉ quyết định restore ngược LIVE sau khi đối soát đầy đủ phần phát sinh.
5. Cần phê duyệt vận hành riêng. Kết quả restore và E2E synthetic của QA-11 chỉ phục vụ TEST. [Runbook](DEPLOYMENT_RUNBOOK.md) · [Diễn tập](COMMERCIAL_MIGRATION_REHEARSAL.md)


## Final RC Closure

Nhánh `codex/final-rc-closure-test` từ `a9de3be36de9de765dcc545e1149c71aa74ddba6`. Schema revision vẫn `6a2c62b` cùng 28 SQL trong 14 cặp migration và guard TEST. Đối chiếu `git rev-parse HEAD` với `head_sha` của [CI Final RC](https://github.com/phucd3/AI-FLOWER/actions/workflows/checkout-address-release-regression.yml?query=branch%3Acodex%2Ffinal-rc-closure-test). Các log dưới đây xác định kết quả ở đúng SHA ứng viên.

| Cổng Final RC | Bằng chứng |
| --- | --- |
| Checkout nhiều shop trên clone đã nâng cấp | `PASS RC two-shop finance and permissions on the restored clone`. Cùng database QA-11 sau restore. Đặt/đọc/hủy qua HTTP, ghi nhận thực xuất và hoàn trả qua service/route trên các kiện nội bộ TEST. Chạy đồng thời hai lần duyệt cùng hồ sơ và đối chiếu đúng một kết quả. |
| RBAC | Bảng phạm vi bên dưới và `rc_clone_finance.py`, `commercial_history_rehearsal.py`, `finance-qa07-postgres.mjs`, `driver_qa06_fixture.py`, `test_crm_ai_postgres.py`. |
| Security | Job Gitleaks, artifact `qa10-dependency-evidence` và `rc-security-decision`. Trivy 0.76.2 quét OS từ tar của các image vừa build, báo Image ID, OS, package và CVE feed timestamp. Npm High/Critical, mọi finding Python và OS High/Critical/Unknown cần đánh giá hoặc xử lý. Thiếu dữ liệu hoặc lỗi scanner là NOT_CHECKED và gate thất bại. |
| HTTP catalog | `RC CATALOG HTTP` từ Caddy HTTPS và Backend production build, cùng bộ dữ liệu TEST 1.000/10.000 sản phẩm, hai biến thể/lô, một lượt warm-up. 20 lượt tuần tự, 24 lượt ở mức song song 3. Log ghi status, p50/p95 gần nhất, JSON byte chưa nén và số dòng. SQL query lấy ở probe PostgreSQL riêng. Chưa đo CPU/RAM hoặc xác nhận công suất LIVE. |

### Kiểm toán số độc lập

Expected là bảng tính sẵn của fixture. Actual được kiểm trong DB và in ở dòng `RC expected=actual VND` sau khi toàn bộ probe hoàn tất. Lượt rehearsal LOCAL PostgreSQL 16 đã đạt các giá trị dưới đây, qua restore độc lập 71 bảng và 44 sequence. Kiểm từng dòng ledger thanh toán/hoàn, audit số dư, quyền Seller chéo shop và báo cáo giá vốn CSV trên cùng clone.

| Khoản | Expected |
| --- | --- |
| Đơn hai shop | Hàng 80.000 + 60.000, giao 9.000 + 9.000, giảm voucher 10.001 và giảm điểm 1.000, khách trả 146.999đ. |
| Nguồn tài trợ | Coupon Seller mẫu 1.001/0 và Platform mẫu 0/1.001. Coupon đồng tài trợ 5.501 do Seller, 4.500 do sàn. 10 điểm chia 5/5. Hold COD 3 điểm được giải phóng khi hủy. 4 điểm hết hạn không tính vào khả dụng. |
| Hoa hồng và Seller | A 3.725, B 2.975. Credit A 62.091 sau hoàn trước quyết toán và B 57.025. Hoàn sau quyết toán thu hồi thêm 17.367 từ ví A. Công nợ tăng 0. |
| Hoàn và loyalty | Khách hoàn 10.000 rồi 20.000. Seller chịu tiền hàng 8.000 rồi 16.000, kèm thu hồi trợ giá theo snapshot. Giảm ngân sách voucher 2.375 Seller và 1.942 Platform. Ví khách 259.000 → 112.001 → 142.001. Điểm 50 → 40 → 42, không phát sinh khoản điểm phải thu hồi trong ca này. Ca thiếu điểm do đã tiêu có probe riêng từ QA-11. |
| Tồn và MIS | Mỗi shop thực xuất 2. Tồn khả dụng 5/5 → 3/3 → 4/3, trả tốt một và hao hụt một tại A. A có giá vốn thực xuất 30.000, trả tốt ghi giảm 15.000. B thiếu giá vốn, giữ giá vốn và lãi gộp ở null. MIS đối chiếu trực tiếp GMV kiện 69.499/59.500, tiền đã ghi nhận 78.499/68.500, hoa hồng, phí giao, hoàn và credit. CSV khớp với dòng báo cáo. |

### Phạm vi quyền tài nguyên

| Chủ thể | Route và giới hạn |
| --- | --- |
| Guest, Customer A/B | `/orders/{id}`, `/cancel`, `/delivery-otp`, `/delivery-photos`, `/delivery-photos/{id}/content`, `/wallet/me`, `/conversations/{id}/messages`. Clone xác minh dữ liệu chủ sở hữu, từ chối chéo, không thêm tin nhắn hoặc khoản hoàn. |
| Seller A/B và Driver A/B | `/seller/products/{id}`, `/seller/finance`, `/drivers/jobs/{id}`, ảnh chứng từ. Clone kiểm sản phẩm vẫn ACTIVE khi người ngoài bị từ chối. Test QA-06/07 giữ bằng chứng GPS/ảnh, giữ tiền/rút tiền, thụ hưởng và COD. |
| Admin tài chính và Admin thường | `/admin/finance/settlements`, `/admin/finance/confirmation` và POST quyết toán. Clone kiểm cả trường hợp có xác thực lại nhưng thiếu quyền nghiệp vụ, khoản quyết toán không được tạo. |
| PENDING_REVIEW, LOCKED, expired, replaced | Clone kiểm tài khoản Seller chờ duyệt, ví của tài khoản khóa và cookie hết hạn. Regression bốn vai trò kiểm thay phiên và WebSocket. |
| CRM, MIS, CSV, ticket, hội thoại/quote, lịch sử AI | Clone đối chiếu `/admin/mis/finance?format=csv` với JSON, quyền truy cập báo cáo qua `/seller/inventory-costing/{shop_id}/report` và `report.csv`. Bằng chứng hiện có ở `test_crm_mis_qa09.py`, `test_crm_ai_postgres.py`, `test_messaging_postgres.py`, `commercial-release.mjs`. Từng tổ hợp actor-tài nguyên chưa có ca rõ ràng thuộc NOT_CHECKED. |

Mặc định **TEST RC NO-GO** khi thiếu điều kiện bắt buộc hoặc có Finding mức chặn chưa được xử lý. **Commercial NO-GO** thuộc giai đoạn vận hành riêng, bao gồm backup/restore Commercial thực tế, đối soát PROCESSING, callback, writer và duyệt Owner/DBA.

Lượt scan đầu tiên `5787587` ghi 54 High và 9 Unknown theo dòng CVE/gói trên Debian 13.8, 7 High trên Alpine 3.24.4. Npm và Python không có finding. Thay đổi image chỉ nhắm `libzstd1` ở Backend, `busybox`, `busybox-binsh`, `ssl_client`, `libcrypto3` và `libssl3` ở Frontend, theo phiên bản đã xác minh trong kho distro. Bản dựng Commercial Backend của RC dùng `COMMERCIAL_RUNTIME_SECURITY=true`. Khả năng ảnh hưởng của các CVE còn lại cần đánh giá theo package/đường gọi thực tế; giá trị severity của scanner không tự chứng minh lỗ hổng trên ứng dụng. Gate vẫn chặn mọi finding thuộc chính sách. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-124851) · [Alpine package index](https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/)

Lượt đo sau vá runtime `079d6e4` ghi **Debian: 53 High, 9 Unknown, 0 Critical** và **Alpine: 0 High/Critical/Unknown**. Hai registry audit và Gitleaks đạt. Đây là số dòng CVE/gói trong artifact, có thể lặp CVE giữa các gói. Chưa có đánh giá khả năng ảnh hưởng hoặc ngoại lệ được duyệt cho Backend. [CI](https://github.com/phucd3/AI-FLOWER/actions/runs/47048127140) · [Kết quả scan](https://github.com/phucd3/AI-FLOWER/actions/runs/47048127140/artifacts/15691366645)

### Kết quả trên SHA ứng viên

- Application `3d286085444c63894c61f9b3b0a8b29d89113e25`, nhánh `codex/final-rc-closure-test`, có ancestor `a9de3be36de9de765dcc545e1149c71aa74ddba6`. Schema revision `6a2c62b`. So diff từ QA-11 giữ nguyên 28 SQL, guard TEST và allowlist fingerprint Gitleaks. Metadata Railway đọc trước push xác nhận các nguồn Git đã kiểm dùng nhánh khác.
- Restore TEST PostgreSQL 16 và hai shop đạt trên LOCAL và trong bước `Commercial migration from populated baseline and encrypted restore` của CI. Đối chiếu 71 bảng/44 sequence, owner/ACL, ledger, media và giá vốn. Rehearsal từ chối DDL từ runtime, chạy đồng thời và rollback có lịch sử mới. Callback ký synthetic được replay và ledger giữ nguyên. [CI đúng SHA](https://github.com/phucd3/AI-FLOWER/actions/runs/47049343708)
- Backend unit 1.188 PASS, 11 skip, 12 subtest PASS. Cả 11 skip trỏ đến fixture disposable PostgreSQL của payOS, được kiểm ở target PostgreSQL payOS/voucher với 33 PASS. Gitleaks PASS với fingerprint hiện hữu. CI 2/3 job PASS. Các bước regression nghiệp vụ, browser bốn vai trò ở 7 viewport và benchmark đều PASS, riêng security policy FAIL theo thiết kế. Các bước upload ảnh QA-02–09 bị skip theo điều kiện nhánh và suites browser đã chạy.
- Trivy `0.76.2`, CVE DB `2026-12-03T01:13:53.815589918Z`. Debian 13.8 (87 package), image `sha256:733c0e0eb58c21a8fcb6742fe582ab1fe132e9e2ca0a6ab28e0d976424a1b0b0`, còn 53 High và 9 Unknown. Alpine 3.24.4 (32 package), image `sha256:a468f4b17cb763140f601e7b176e6f8153b29a89ae591e20216196d6a61d42fb`, không có High/Critical/Unknown. Npm và Python báo 0 finding. [Artifact scanner, package và CVE](https://github.com/phucd3/AI-FLOWER/actions/runs/47049343708/artifacts/15691048382)
- Scanner không có phiên bản vá cho các dòng Debian mức chặn trong artifact này. Kiểm tra trên image LOCAL cho thấy mô-đun Python `_ssl` liên kết thư viện OpenSSL hệ thống và `_sqlite3` liên kết SQLite hệ thống. Điều này xác nhận package được dùng khi mô-đun tải, còn khả năng ứng dụng chạm đường mã cụ thể của từng CVE chưa xác minh. Các nhóm util-linux, ncurses, systemd, Perl, dpkg và seccomp cần đối chiếu công dụng và bản vá distro. Gate tiếp tục chặn. Không có ngoại lệ đã phê duyệt.

Cổng TEST RC **NO-GO**. Một số tổ hợp actor và tài nguyên AI/ticket vẫn chưa được kiểm trực tiếp. Commercial **NO-GO**. [Quyết định security gate](https://github.com/phucd3/AI-FLOWER/actions/runs/47049343708/artifacts/15693137647)

### Kết quả benchmark Caddy trên CI TEST

Cùng PostgreSQL 16 disposable và fixture, HTTP `200` ở mọi lượt. Baseline `a9de3be`, ứng viên `3d28608`. Số đo p50 / p95 theo ms, byte JSON chưa nén. Có 20 mẫu tuần tự và 24 mẫu song song mức 3 cho mỗi tổ hợp. Hai lượt chạy dùng cùng Caddy. Giới hạn quan hệ sau chọn trang, tối đa 100 với mặc định 24.

| Sản phẩm | Từ khóa | Baseline 1 | RC 1 | Baseline 3 | RC 3 | Byte baseline | Byte RC |
| --- | --- | --- | --- | --- | --- | ---: | ---: |
| 1000 | Một SP | 22,1 / 23,8 | 22,6 / 25,1 | 57,4 / 168,4 | 57,6 / 60,4 | 826 | 826 |
| 1000 | Nhiều SP | 303,1 / 321,7 | 18,9 / 19,7 | 718,0 / 901,7 | 36,4 / 152,9 | 831874 | 20020 |
| 1000 | Trống | 294,8 / 301,6 | 17,2 / 18,4 | 792,6 / 864,8 | 33,1 / 35,7 | 832699 | 20020 |
| 10000 | Một SP | 136,6 / 138,8 | 144,0 / 148,5 | 384,5 / 392,7 | 402,9 / 516,1 | 836 | 836 |
| 10000 | Nhiều SP | 2656,8 / 2913,2 | 29,0 / 30,5 | 6920,3 / 7653,2 | 48,2 / 54,0 | 8381066 | 20161 |
| 10000 | Trống | 2542,9 / 2638,0 | 25,1 / 25,7 | 6688,0 / 7268,7 | 42,1 / 46,6 | 8381901 | 20161 |

Probe SQL PostgreSQL ghi 6 SELECT cho 1 hoặc 24 sản phẩm ở cả hai quy mô. Dữ liệu đo cho thấy truy vấn rộng giảm mạnh tải, truy vấn một kết quả chậm hơn ở 10.000 sản phẩm trong cả lượt LOCAL và CI. Mỗi trang phản ánh danh mục đang đọc, vì vậy thứ tự ổn định ở cùng trạng thái và số dòng từng trang có thể dịch chuyển nếu Seller sửa danh mục giữa hai yêu cầu. Chưa đo CPU/RAM và chưa đo công suất LIVE.


## RC Security Remediation

Baseline `3d286085444c63894c61f9b3b0a8b29d89113e25`, CI #47049343708. Schema revision `6a2c62b`, 28 SQL và guard TEST giữ nguyên. Lượt này tự rà soát phòng thủ. Các kịch bản nghiệp vụ chỉ dùng fixture. [Baseline scan](https://github.com/phucd3/AI-FLOWER/actions/runs/47049343708/artifacts/15691048382)

### Advisory trong image Debian ban đầu

Phiên bản lấy theo source hoặc binary trong artifact. Trivy không có `FixedVersion` cho 62 dòng chặn trên Trixie. `Open` bên dưới biểu thị trạng thái tracker của distro. Severity giữ nguyên theo policy CI kể cả khi upstream dùng mức khác. [Debian Security Tracker](https://security-tracker.debian.org/tracker/) · [OpenSSL upstream](https://www.openssl-library.org/news/vulnerabilities/)

| Source và mức | Advisory | Đang cài và trạng thái distro | Điều kiện ảnh hưởng và đối chiếu ứng dụng |
| --- | --- | --- | --- |
| util-linux · 36 High | [76642](https://security-tracker.debian.org/tracker/CVE-2026-76642), [78408](https://security-tracker.debian.org/tracker/CVE-2026-78408), [78409](https://security-tracker.debian.org/tracker/CVE-2026-78409), [78410](https://security-tracker.debian.org/tracker/CVE-2026-78410) | Source `1:2.41.5-0+deb13u1`, chín binary, Trixie open, Bookworm không ảnh hưởng theo từng advisory | Cần luồng mount có đặc quyền hoặc luồng namespace/cgroup. Runtime vẫn dùng UID mặc định. Route app, migrator Python và job TEST không gọi các lệnh này. Không suy rộng sang mọi cấu hình container. |
| openssl · 6 High | [107494](https://security-tracker.debian.org/tracker/CVE-2026-107494), [124709](https://security-tracker.debian.org/tracker/CVE-2026-124709) | `3.5.9-1~deb13u1`, Trixie open, Bookworm không ảnh hưởng, upstream sửa `3.5.10` | Cần phiên QUIC kết nối tới stack ảnh hưởng. Python dùng TLS qua OpenSSL hệ thống. Backend Uvicorn nhận HTTP nội bộ, TLS đầu vào terminates tại Caddy. Điều kiện QUIC tách biệt với việc thư viện có mặt. |
| ncurses · 4 High | [2025-69720](https://security-tracker.debian.org/tracker/CVE-2025-69720) | `6.5+20250216-2`, cả hai open | Cần đường đọc dữ liệu terminal qua ncurses. Không thấy luồng terminal trong HTTP; phiên shell vận hành là phạm vi khác. |
| sqlite3 · 3 High | [119373](https://security-tracker.debian.org/tracker/CVE-2026-119373), [119374](https://security-tracker.debian.org/tracker/CVE-2026-119374), [119379](https://security-tracker.debian.org/tracker/CVE-2026-119379) | `3.46.1-7+deb13u2`, cả hai open | Hai advisory về FTS5 và một về changeset. Python liên kết SQLite, Commercial bắt buộc PostgreSQL và đường upload không mở database SQLite. |
| systemd · 2 High | [16742](https://security-tracker.debian.org/tracker/CVE-2026-16742) | `257.13-1~deb13u1`, cả hai open | Advisory liên quan luồng systemd-homed cục bộ. Image có libsystemd/libudev. Entrypoint chạy Uvicorn, không chạy homed. |
| acl · 1 High | [54369](https://security-tracker.debian.org/tracker/CVE-2026-54369) | `2.3.2-2+b1`, cả hai open | Cần luồng thao tác ACL lên đường dẫn do đối phương chi phối. Không thấy app gọi libacl từ route. Giữ nguyên ACL và UID/GID volume. |
| perl · 1 High, 1 Unknown | [9538](https://security-tracker.debian.org/tracker/CVE-2026-9538), [40558](https://security-tracker.debian.org/tracker/CVE-2026-40558) | `5.40.1-6+deb13u1`, cả hai open | Archive::Tar và Net::FTP. Runtime xử lý ảnh/media bằng Python và không có luồng FTP/Perl trong app. |
| dpkg · 1 Unknown | [91094](https://security-tracker.debian.org/tracker/CVE-2026-91094) | `1.22.22`, cả hai open | Liên quan unpack nguồn Debian. Pipeline dùng kho distro ký chính thức. Support upload không cài gói hệ điều hành. |
| libseccomp · 7 Unknown | [402D17](https://security-tracker.debian.org/tracker/TEMP-0000000-402D17), [414660](https://security-tracker.debian.org/tracker/TEMP-0000000-414660), [43231F](https://security-tracker.debian.org/tracker/TEMP-0000000-43231F), [AE2C66](https://security-tracker.debian.org/tracker/TEMP-0000000-AE2C66), [ED49F3](https://security-tracker.debian.org/tracker/TEMP-0000000-ED49F3), [F88C7E](https://security-tracker.debian.org/tracker/TEMP-0000000-F88C7E), [FCA4C0](https://security-tracker.debian.org/tracker/TEMP-0000000-FCA4C0) | `2.6.0-2`, cả hai open | Liên quan tạo/biên dịch filter và thực thi chính sách syscall. Uvicorn không cấu hình filter bằng libseccomp trong image. Host/container runtime có phạm vi riêng, chưa kiểm. |

### So sánh image

Trivy 0.76.2 xác minh checksum binary Linux, DB `2026-12-03T01:13:53.815589918Z`. Số dòng lần lượt Critical/High/Unknown. Tất cả image thử `linux/amd64`, Python 3.12.16, ba phương án kiểm import thư viện native và startup cục bộ. Không hạ nhãn mức độ hoặc thêm ngoại lệ.

| Image thử | Base OCI index digest, Docker config digest của image thử | Critical/High/Unknown và quyết định |
| --- | --- | --- |
| Debian 13.8 cập nhật gói hỗ trợ | Base `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`, config `sha256:8ca12f4b850aae22f2e71802e66910bc2263a053a19b32206fd1836ce6517da1` | 0/53/9, loại. Các gói còn lại ở phiên bản mới nhất từ repo Trixie đã thử. |
| Debian 12.15 cập nhật gói hỗ trợ | Base `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`, config `sha256:f4a66808c6e65d37df2e29142f2d7de18c9de751b0cc21638ce9771cfb3b7a87` | 2/91/9, loại. Hai dòng Critical trong scanner là `zlib1g` [CVE-2023-45853](https://security-tracker.debian.org/tracker/CVE-2023-45853) và `libsqlite3-0` [CVE-2025-7458](https://security-tracker.debian.org/tracker/CVE-2025-7458). |
| Alpine 3.24.4, cập nhật chọn lọc | Base `sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89`, config `sha256:117822cf5b46a5c249d0ef641218eb19438e6ceffe005fd6193ebcfe158c36e2` | 0/0/0, chọn. Bản thử đầu có 16 High cùng `krb5-libs 1.22.2-r1`. Bản cuối dùng `1.22.3-r0`, OpenSSL `3.5.10-r0` và BusyBox `1.37.0-r32`. [Alpine package](https://pkgs.alpinelinux.org/package/v3.24/main/x86_64/krb5-libs) · [MIT Kerberos 1.22.3](https://web.mit.edu/kerberos/krb5-1.22/krb5-1.22.3.html) |

Preflight LOCAL cùng gate: npm, pip và hai OS đều PASS. Backend có 38 gói OS, 35 dependency Python, OpenSSL 3.5.10, CA và timezone Việt Nam, Pillow, bcrypt, cryptography, psycopg binary. Gói Medium/Low tiếp tục được lưu trong JSON scan, nằm ngoài mức chặn hiện hành. Không có ngoại lệ đã kích hoạt.

### Hợp đồng build và quyền

CI nhánh này build `backend/Dockerfile.commercial` với base digest và các phiên bản tối thiểu bắt buộc, dùng cùng image cho runtime và migrator. `backend/Dockerfile` và cấu hình Academic giữ nguyên. CI ghim Docker Engine ID ngay sau build, dùng chính ID đó cho test, danh mục Python và scan. Gate đối chiếu hash config từ archive chính xác với kết quả Trivy. Metadata build, Docker Engine ID và config digest có nghĩa riêng. Chỉ một image load để test; đây chưa phải manifest đăng trên registry. Lần phát hành riêng cần Owner duyệt đường dẫn Dockerfile với root `/backend` hoặc dùng chính artifact đã kiểm bằng digest. Nếu Railway rebuild, image mới phải quét và xác minh đồng nhất trước khi chuyển traffic. `pg_dump` và `pg_restore` tiếp tục dùng PostgreSQL client ở đích backup/restore theo runbook.

Probe quyền trên bản restore kiểm Customer A/B, phạm vi ticket của Seller theo shop, Driver, Guest, LOCKED, PENDING_REVIEW và JWT hết hạn. Kiểm request bị chặn không thêm ticket, event, message, bản ghi AI hoặc gọi adapter AI mock. Customer đọc ticket của mình và Admin xử lý hợp lệ. Public `/ai/chat` giữ nguyên. Chromium 390/1440 kiểm lịch sử theo tài khoản; desktop mở lại hội thoại của tài khoản gốc trong cùng browser mà không gọi backend. Lịch sử trình duyệt nằm trong localStorage cùng origin. Phạm vi này xác minh cách ly qua giao diện sản phẩm. Người có quyền đọc trực tiếp dữ liệu của browser profile vẫn nằm ngoài ranh giới của test.
