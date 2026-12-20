# Runbook đóng gói và kiểm tra triển khai

## Railway staging

**Trạng thái ngày 21/11/2026 · BLOCKED.** Đã kiểm tra cấu hình và chạy probe trên Docker Desktop cô lập. Cần project Railway chuyên biệt, quyền kết nối GitHub, đích HTTPS staging, secret staging và xác nhận deploy staging để chạy nghiệm thu tại đích.

### Service và phạm vi mạng

| Service | Cấu hình |
|---|---|
| `flower-staging-frontend` | GitHub root `/frontend`, build [Dockerfile](../frontend/Dockerfile), Caddy port 8080, healthcheck `/frontend-health`. Chỉ service này có domain HTTPS. |
| `flower-staging-api` | GitHub root `/backend`, dùng [Dockerfile FastAPI](../backend/Dockerfile), port 8000 trên private network, pre-deploy `python -m app.railway_staging check-schema`, start `python -m app.railway_staging serve`, healthcheck `/ready`. |
| Worker | Nằm trong lifespan FastAPI. Giữ một replica, một tiến trình Uvicorn, tắt Serverless. Worker xử lý offer hết hạn, điều phối nội bộ và dọn vị trí. |
| `flower-staging-postgres` | Image `pgvector/pgvector:0.8.7-pg16-trixie`, private port 5432, volume `flower-staging-postgres-data` tại `/var/lib/postgresql/data`, `PGDATA` ở thư mục con `pgdata`. Start kiểm tra mount trước khi chạy entrypoint image. |
| Media | Volume `flower-staging-media` tại `/srv/ai-flower-media` trên API. Startup kiểm tra mount và quyền ghi. Giữ nguyên đường dẫn tuyệt đối khi redeploy và restore để đọc được chứng từ cũ. |

IaC dùng một replica mỗi service tại Singapore. Xác nhận gói Railway cho phép **hai volume** tương ứng 5 GiB và 2 GiB tại region này. Dùng project riêng với environment mới tên `staging`, private network có IPv4, GitHub branch staging và tài khoản kiểm thử riêng. Không sao chép config, token, bản DB hoặc media production vào môi trường này. Ứng dụng dùng `APP_ENV=production` để bật các rào an toàn tương đương production ngay trên staging. [IaC Railway](https://docs.railway.com/infrastructure-as-code/reference) · [Private networking](https://docs.railway.com/networking/private-networking/how-it-works) · [Volumes](https://docs.railway.com/volumes)

Frontend build dùng `VITE_API_BASE=/api/v1`. Caddy chuyển `/api`, `/media`, `/health` và `/ready` về FastAPI nguyên đường dẫn, phục vụ assets và trả SPA shell cho route lồng. TLS kết thúc tại Railway edge. Giữ CORS rỗng cho cùng origin, CDN edge tắt, API và DB không có public domain/TCP proxy. Đăng nhập hiện dùng Bearer JWT lưu trong browser localStorage, không phát session cookie. Chặn đọc `/media/delivery_photos/*` qua mount tĩnh, đọc qua API theo quyền. [Caddyfile](../frontend/Caddyfile) · [HTTPS trên Railway](https://docs.railway.com/networking/domains/working-with-domains)

### Bootstrap DB và deploy

1. Sau khi có project và xác nhận chỉ làm trên staging, tạo DB service trước với image, tên, biến không nhạy cảm, start và volume như [graph](../.railway/railway.ts). Cấu hình `POSTGRES_PASSWORD` trong Railway Variables của DB và seal. Chờ `pg_isready` và kiểm tra log đã khởi động trên volume. Thực hiện bootstrap trên DB rỗng đúng tên `ai_flower_staging`, với `flower_staging_admin`, ngay trong private network. Chạy [bootstrap-staging.sql](../.railway/bootstrap-staging.sql) trong psql. Sau đó đặt hai mật khẩu khác nhau qua prompt `\password flower_staging_migrator` và `\password flower_staging_api`. Quản lý mật khẩu trong secret store. Với DB phục hồi hoặc DB đã có dữ liệu, xác minh ownership và grants trước migration, dùng bản sao riêng để thử.

2. Với DB mới, đăng nhập bằng `flower_staging_migrator` sau khi đặt mật khẩu và chạy [default-privileges-staging.sql](../.railway/default-privileges-staging.sql) trước khi tạo bảng baseline. Tạo job Railway riêng chạy đúng commit backend, root `/backend`, start `python -m app.railway_staging migrate`, không public domain, cron, healthcheck hay retry tự động. Dùng các biến nhận diện staging như API và các JWT/OTP staging riêng của job, cấp `DATABASE_URL` và `STAGING_MIGRATION_DATABASE_URL` cho hai vai trò tương ứng. `STAGING_DATABASE_HOST` trỏ DB private. Khóa advisory và timeout chờ khóa 15 giây giữ một lượt upgrade mỗi lúc. Job cần ra mã 0 và báo schema sẵn sàng cho role API. Gỡ quyền kết nối migrator khỏi job sau khi hoàn tất. Cấp lại khi có migration được duyệt. API chỉ nhận DSN của `flower_staging_api`; pre-deploy của API kiểm schema chỉ đọc, không cần media volume. DSN theo dạng `postgresql://<role>:<uri-encoded-password>@flower-staging-postgres.railway.internal:5432/ai_flower_staging`. Không thêm tham số DSN. Kiểm SQL sau dưới vai trò kiểm tra trên DB đích. [Railway pre-deploy](https://docs.railway.com/deployments/pre-deploy-command)

   ```sql
   SELECT current_database(), current_user;
   SELECT extversion FROM pg_extension WHERE extname = 'vector';
   SELECT to_regclass('product_embeddings'), to_regclass('ix_product_embeddings_cosine');
   SELECT has_schema_privilege('flower_staging_api', 'public', 'CREATE');
   ```

   Giá trị cuối phải là `false`. Runtime dùng grants trên bảng và sequence, role migrator sở hữu schema objects. Với schema có sẵn, so ownership và grants trên các bảng hiện hữu, vì default privileges chỉ áp dụng khi tạo đối tượng mới.

3. Tạo/cấu hình các service còn lại bằng đúng tên trong graph. Cấp API `DATABASE_URL`, `JWT_SECRET`, `DELIVERY_OTP_SECRET`, `DELIVERY_OTP_LEGACY_SECRET` từ staging secret store. Giữ signing secrets ổn định giữa các lần redeploy để duy trì phiên. Đặt `ROAD_DISTANCE_PROVIDER=disabled` và `RECOVERY_MODE=false` ban đầu. Chỉ cấp `VIETMAP_API_KEY` trong Variables đã seal của API, không dùng Shared Variables hoặc `VITE_*`. Cấu hình Email OTP theo mục Railway Trial bên dưới. Để demo, cần bộ fixture staging được duyệt gồm tài khoản Customer, Seller, Driver, Admin đã xác minh, catalog, tồn kho và tọa độ đã đối chiếu. Dùng cơ chế cấp tài khoản có phê duyệt hoặc baseline tổng hợp của khu vực staging. Seed SQLite và bootstrap Admin chỉ dành cho DEV giữ nguyên rào an toàn. `GRAB_WEBHOOK_SECRET` chỉ cần nếu có ca callback lịch sử được duyệt trên staging. Giữ cấu hình optional vắng mặt hoặc giá trị hợp lệ. Kiểm repo GitHub và branch chuyên dụng, tắt auto-deploy khi chuẩn bị thay đổi vận hành và phối hợp migration trước commit tương ứng.

4. Từ root checkout có Git đã được phê duyệt, cài Railway CLI hiện hành hỗ trợ IaC và link project/environment staging. Đặt `FLOWER_RAILWAY_PROJECT_ID`, `FLOWER_RAILWAY_GITHUB_REPO` (dạng `owner/repo`) và `FLOWER_RAILWAY_GITHUB_BRANCH` bằng giá trị đích được duyệt. Đây là thông tin chọn đích, không phải bí mật. Chạy plan mặc định đã che giá trị biến. So tên/ID service, repo/root, image, network, pre-deploy, một replica và **ID cả hai volume**. Dừng nếu plan đề xuất xóa, tháo hoặc thay volume, chuyển region hay tác động production. Không dùng tùy chọn in giá trị đã giải mã. Sau khi duyệt plan mới apply trên staging. Cấp generated HTTPS domain cho frontend với port 8080 trong dashboard sau khi được duyệt. [CLI plan/apply](https://docs.railway.com/cli/config)

   ```powershell
   npm ci --prefix .railway --ignore-scripts
   railway status
   railway config plan
   ```

5. Routing chỉ bật khi chủ môi trường duyệt staging và key Route v4. Khi đó đặt `ROAD_DISTANCE_PROVIDER=vietmap`, chạy [live motorcycle và checkout](ROUTING_TEST_EVIDENCE.md) trên dữ liệu thử. Khi provider tắt hoặc lỗi, kiểm quote cần routing từ chối trước khi tạo đơn. Kiểm checkout chỉ có Wallet/COD. Giữ VietQR legacy để đọc và đối soát. Xác nhận chặn đường tạo booking Grab mới, giữ dữ liệu và đối soát booking cũ. Các bước đối soát và nghiệp vụ dùng checklist bên dưới.

### Phát hành payOS với tạo link bị khóa

1. Trước khi phát hành, xác minh branch, tắt Auto Deploy, xem riêng các thay đổi cấu hình đang chờ và ghi lại revision backend/frontend có thể rollback. Giữ `APP_ENV=production`, `PAYOS_ENABLED=false` và `PAYOS_RECONCILIATION_ENABLED=false`. Đối chiếu `FLOWER_STAGING_PROJECT_ID` và `FLOWER_STAGING_ENVIRONMENT_ID` với ID đã duyệt của Railway staging. Railway cấp `RAILWAY_PROJECT_ID`, `RAILWAY_ENVIRONMENT_ID`, `RAILWAY_ENVIRONMENT_NAME` và `RAILWAY_SERVICE_NAME`.
2. Tạo `pg_dump -Fc` nhất quán từ `ai_flower_staging` qua private network bằng role backup đã được duyệt. Lưu archive mã hóa cùng checksum, phiên bản PostgreSQL/pgvector và thông tin role/owner riêng để có thể phục hồi ACL. Dùng `pg_restore --exit-on-error` vào database cô lập, sau đó đối chiếu số lượng và tổng tiền của đơn, ví, voucher, phiên bản schema, owner/ACL và giá trị sequence. Ra quyết định migration sau khi diễn tập restore đạt.
3. Trên DB hiện hữu, DBA xác minh `flower_staging_migrator` có `REFERENCES` trên `public.orders(id)` và runtime không có quyền DDL. Nếu `TEMP` vẫn đến từ `PUBLIC`, DBA rà soát các role còn lại trước khi thu quyền `TEMPORARY` trên database staging khỏi `PUBLIC` và `flower_staging_api`. Không sửa grants của các bảng hiện hữu để cài payOS.
4. Sau khi baseline sẵn sàng, xác minh version `20261122_external_checkout`. Nếu chưa có ledger, chạy `python -m app.railway_staging migrate-payos` một lần. Sau đó chạy `python -m app.railway_staging migrate-payos-routing` một lần nếu bảng `public.payos_routing_quotes` chưa có. Chạy thủ công trên `flower-staging-migration` qua private network với `STAGING_MIGRATION_DATABASE_URL`, `STAGING_DATABASE_HOST` và các biến nhận diện Railway. Xác minh runtime chỉ có `SELECT` và `INSERT` trên bảng revision. Gỡ credential migrator khi xong. Kiểm tra `/health`, `/ready`, checkout COD/Wallet, và việc API từ chối tạo link payOS khi cờ tắt.
5. Trước khi duyệt pilot, xác minh vai trò vận hành webhook, đối soát timeout/khoản đến muộn và hoàn tiền thủ công. Giới hạn danh sách `PAYOS_PILOT_CUSTOMER_IDS` và một cửa hàng mỗi đơn. Bật riêng đối soát khi được phép kiểm tra đăng ký webhook. Kênh merchant payOS là kênh thật, kể cả khi ứng dụng chạy trên Railway staging.
6. Đối với đơn payOS có trạng thái vận chuyển `ROUTING_REVIEW`, kiểm tra hai địa điểm thực tế và yêu cầu giao ghi trên đơn. Admin có thể xác minh lại bằng `PUT /api/v1/admin/delivery-jobs/{job_id}/legacy-routing-attestation` với ID địa chỉ của khách khớp bản lưu trên đơn, fingerprint mới của shop và tham chiếu bằng chứng. Sau khi xác minh, sử dụng lại luồng Seller và dispatch thông thường. Nếu địa chỉ không còn khớp hoặc Vietmap chưa khả dụng, giữ đơn để vận hành xử lý. Biên nhận đến muộn vẫn đi qua đối soát thanh toán. Mọi quyết định hoàn tiền payOS cần quy tắc hoàn tiền và chứng từ đã được duyệt.
7. Rollback trước hết bằng cách tắt tạo link và giữ revision hỗ trợ đối soát cho các link đã phát hành. Dùng migrator với `psql -v ON_ERROR_STOP=1` trên đúng DB staging. Chỉ rollback bảng revision bằng `20261123_payos_routing_quote.down.sql` khi bảng còn rỗng. Chỉ rollback ledger bằng `20261122_external_checkout.down.sql` khi attempts và receipts còn rỗng. Giữ schema và sửa tiến khi đã lưu revision hoặc có dữ liệu ledger để bảo toàn bằng chứng giao nhận và thanh toán.

#### Đối soát biên nhận payOS cần rà soát

1. Với đơn đang chờ thanh toán, `requires_review=true` giữ đơn và ẩn link thanh toán. Hỗ trợ hướng dẫn khách kiểm tra sao kê và chờ đối soát trước khi chuyển thêm. Admin có thể gọi `POST /api/v1/admin/orders/{order_id}/payments/payos/reconcile` để kiểm tra trạng thái từ payOS. API trả cờ rà soát hoặc `409` nếu kết quả chưa đủ để xác nhận. Bảng đối soát Admin hiện phục vụ các hồ sơ tài chính nghiệp vụ và chưa có danh sách biên nhận payOS chờ rà soát.
2. DBA được cấp quyền đọc kiểm tra biên nhận theo ID đơn trên database thương mại đã xác minh là `ai_flower_commercial`. So sánh mã đơn payOS, mã link, tham chiếu ngân hàng và số tiền với kênh merchant thương mại đã duyệt và sao kê. `REVIEW` lưu bằng chứng và không xác nhận đơn hoặc ghi thu. Với bản có hỗ trợ biên nhận sai số tiền, giá trị `received_vnd` khác `expected_vnd` trong hàng `REVIEW` là chênh lệch cần đối soát. Chênh lệch ở hàng `APPLIED` là lỗi bất biến sổ cái. Bản Checkout `2bd6c40` trả `400` cho webhook sai số tiền, nên cần tra cứu kênh payOS và sao kê khi không có biên nhận trong DB. [payOS API](https://payos.vn/docs/api/)

   ```sql
   \prompt 'ID đơn hàng: ' order_id
   BEGIN READ ONLY;
   SELECT a.order_id, a.reference AS payos_order_code, a.provider_link_id,
          a.amount_vnd AS expected_vnd, r.amount_vnd AS received_vnd,
          r.transaction_id, r.disposition, r.created_at
   FROM public.external_payment_attempts a
   JOIN public.external_payment_receipts r ON r.attempt_id = a.id
   WHERE a.provider = 'PAYOS' AND r.provider = 'PAYOS' AND a.order_id = :'order_id'::integer
   ORDER BY r.created_at, r.transaction_id;
   COMMIT;
   ```

3. Với tiền đã về sai số, tới muộn hoặc thu thêm, lưu tham chiếu đối soát và chứng từ trong hồ sơ nội bộ có kiểm soát quyền. Finance xác minh độc lập và áp dụng chính sách đã duyệt để xử lý khoản tiền qua merchant hoặc ngân hàng. Chỉ ghi đã hoàn khi có bằng chứng tiền thực sự chuyển và người duyệt độc lập. Nếu đơn vẫn chờ thanh toán và phải làm lại, Admin dùng luồng hủy đơn hiện có sau khi Finance xác nhận cách xử lý tiền. Giữ nguyên biên nhận để đối chiếu về sau. Luồng này hiện cần xử lý thủ công và chưa có thao tác xác nhận lại đơn đang chờ hoặc đóng biên nhận `REVIEW` trong ứng dụng.

### Cổng xác nhận staging

- [ ] CI cục bộ đạt backend, frontend, PostgreSQL, payOS mock, Playwright, hai Docker production build và Gitleaks.
- [ ] Kiểm tra revision dự kiến, backup/restore và ACL migration theo các bước trên. Thực hiện smoke OTP, đăng nhập, shop, biến thể, COD, Wallet và theo dõi giao.
- [ ] Giữ payOS, đối soát payOS, MoMo và thẻ khóa. Kiểm thử payOS bằng provider mô phỏng trên TEST cô lập. Chuẩn bị fixture Vietmap có bằng chứng lấy/giao và người phụ trách đối soát, hoàn tiền. payOS chỉ cung cấp API thật. Dùng kênh merchant đã xác minh sau khi pilot thật được phê duyệt riêng. [Môi trường test payOS](https://payos.vn/docs/moi-truong-test/)

### Email OTP trên Railway Trial

Đặt `EMAIL_PROVIDER=resend`, `EMAIL_FROM` và `RESEND_API_KEY` trong Variables của service FastAPI staging. Seal API key và cấp quyền Sending access giới hạn vào domain đã xác minh. `EMAIL_FROM` có dạng `AI FLOWER <otp@domain-da-xac-minh>`. Resend gửi qua HTTPS trên cổng 443. SMTP vẫn là mặc định cho môi trường đã cấu hình SMTP, với `MAIL_FROM` là tên biến sender cũ. [Railway outbound networking](https://docs.railway.com/networking/outbound-networking) · [Resend API keys](https://resend.com/docs/dashboard/api-keys/introduction)

Để gửi tới người dùng staging, xác minh domain hoặc subdomain do dự án quản lý trong Resend bằng các bản ghi DNS Resend cung cấp. Sender `onboarding@resend.dev` chỉ dùng thử với email của tài khoản Resend. Giữ `DEMO_OTP_SINK_ENABLED=false`. Sau khi deploy được duyệt, kiểm đăng ký, gửi lại, xác minh và đặt lại mật khẩu bằng hộp thư thử được phép. Khi Resend từ chối, đối chiếu status trong log ứng dụng với dashboard Resend. [Resend domains](https://resend.com/docs/dashboard/domains/introduction) · [Giới hạn sender test](https://resend.com/docs/knowledge-base/403-error-resend-dev-domain)

### Smoke và giám sát trên Railway

Cấp `FLOWER_STAGING_ORIGIN` bằng HTTPS origin đã duyệt. Tạo ảnh công khai và ảnh chứng từ có record được sinh trên staging, ghi ID và đường dẫn của fixture trong hồ sơ kiểm thử. Thay giá trị mẫu trong lệnh bằng dữ liệu fixture thật.

```powershell
python backend/verify_staging.py --railway --public-media /media/release-public.png --private-media /media/delivery_photos/release-private.png --private-photo-id 1
```

Script gửi GET/OPTIONS, xác minh TLS, asset MIME, trạng thái 404, refresh SPA, từ chối CORS ngoài origin, liveness/readiness và từ chối truy cập ảnh riêng khi thiếu quyền. Xác minh thêm Browser đăng nhập/refresh, upload, tài khoản đúng quyền đọc được ảnh riêng, tài khoản khác bị từ chối và ảnh/hash, bản ghi DB, phiên Bearer giữ nguyên sau khi redeploy API/DB với cùng volume. Chạy ca đơn nội bộ, Wallet/COD và offer hết hạn bằng tài khoản kiểm thử sau khi routing được bật. Ghi commit, deployment ID, volume ID, origin test, HTTP status, ảnh fixture và thời điểm. Bật monitor HTTPS độc lập cho `/health`, `/ready`, cảnh báo 5xx, dung lượng hai volume, kết nối DB và độ trễ worker. Railway healthcheck chỉ làm cổng deploy. Tránh ghi token, request body hoặc query có key vào log. [Healthchecks](https://docs.railway.com/deployments/healthchecks) · [Logs](https://docs.railway.com/observability/logs)

### Checkpoint, restore và rollback trên Railway

1. Chốt một cửa sổ ghi đã duyệt. Đóng ingress writer/callback (503 để retry) và dừng deployment API/worker đang ghi. Để truy cập media khi sao lưu, chạy image/API giữ cùng volume với `RECOVERY_MODE=true` và healthcheck tạm `/health`. Xác nhận `/ready` trả 503, writer/callback bị chặn, deployment cũ đã dừng và không còn writer DB bên ngoài. Giữ DB service chạy để dump. Đưa healthcheck về `/ready` khi cho ghi trở lại.
2. Từ tiến trình backup trong private network, chạy `pg_dump --dbname=service=ai_flower_staging_backup --format=custom --file=checkpoint.dump`, kiểm danh mục bằng `pg_restore --list checkpoint.dump`. Sao lưu toàn bộ media bằng backup volume và bản lưu trữ mã hóa, tính SHA-256 cho manifest. Ghi cùng checkpoint gồm thời điểm, LSN, số dòng và tổng tiền đối soát, ID hai volume/snapshot, manifest media, image digest, phiên bản secret, kích thước, gap lưu lượng và callback chờ retry. Lưu bản dump và media theo quyền riêng, ngoài vòng đời của hai volume. Railway snapshots là độc lập. Theo dõi giới hạn dung lượng và lịch giữ backup.
3. Diễn tập trên staging được tách khỏi bản đang phục vụ. Native volume restore chỉ hỗ trợ cùng project/environment và tạo volume mới thay chỗ mount trước đó. Với đích cô lập, dùng bản dump và archive đã mã hóa. Bootstrap role và pgvector trên DB rỗng đúng major, rồi dùng `pg_restore --single-transaction --no-owner --no-acl --no-comments --dbname=service=ai_flower_staging_migration checkpoint.dump` với profile migrator của đích phục hồi mới. Bỏ khôi phục metadata `COMMENT` vì extension đã được tạo bởi DBA và migrator không có quyền sửa comment của extension. Kiểm ownership, grants, constraints, ledger, ảnh và ID lịch sử. Giữ path media cũ. Giữ writer và worker tắt tới khi so DB/media, reconciliation của giao dịch/callback sau checkpoint và thử retry idempotent hoàn tất. Đo RPO/RTO tại staging, kiểm WAL/PITR riêng nếu cần RPO ngắn hơn checkpoint DB/media. Giữ volume cũ đến khi nghiệm thu. [Volume backup/restore](https://docs.railway.com/volumes/backups) · [PostgreSQL PITR](https://www.postgresql.org/docs/16/continuous-archiving.html)
4. Nếu lỗi chỉ ở ứng dụng, chọn deployment đã smoke trên Railway và kiểm tương thích schema, signing keys, DB/media IDs, biến staging và chặn booking cũ trước rollback. Railway Rollback phục hồi image **và custom variables**. Chỉ phục hồi DB/media đồng bộ nếu dữ liệu cần quay về, sau khi duyệt cách đối soát dữ liệu mới hơn checkpoint. Chạy lại smoke với worker bật, giữ audit và xác nhận cảnh báo đã về trực vận hành. [Deployment rollback](https://docs.railway.com/deployments/deployment-actions)

### Bằng chứng cục bộ ngày 21/11/2026

- `docker build --tag ai-flower-railway-local-api:20261121 backend` và `docker build --tag ai-flower-railway-local-frontend:20261121 frontend` thành công. SDK 3.17.0 dựng đúng ba service và hai volume từ context thử và từ chối context production hoặc project ID khác. `docker compose -f backend/compose.staging.yaml config --no-env-resolution --quiet` qua với cấu hình thử.
- Trên network Docker dùng một lần, kiểm lệnh `check-schema` trước migration và sau khi bỏ index trong DB thử. Cả hai lần từ chối startup. Chạy `migrate` hai lần liên tiếp thành công bằng role giới hạn. PostgreSQL 16.15 có pgvector 0.8.7 và index HNSW của ứng dụng. Role API được ghi bảng nhưng thiếu quyền tạo schema object. Startup API từ chối khi không mount media.
- Smoke qua HTTP loopback bằng Caddy và FastAPI đạt **12/12**. Thay container PostgreSQL và API giữ nguyên hàng DB, byte ảnh công khai và phiên Bearer. Dump logic phục hồi vào PostgreSQL Docker riêng với role migrator. Lượt đầu vướng quyền ghi comment cho pgvector, lượt dùng `--no-comments` khôi phục được dữ liệu và kiểm grant API thành công.
- `python backend/tests/integration/run_disposable.py` đạt **18/18** ở PostgreSQL cô lập. Pytest nhóm `test_cors.py`, `test_grab_webhook.py`, `test_wallet.py`, `test_delivery_photo_security.py`, `test_railway_staging.py`, `test_staging_smoke.py` đạt **62/62** với thiết lập thử cô lập. HTTPS, mạng Railway, native backup, callback khi replay trên staging và RPO/RTO thực tế còn chờ môi trường.

## Đích và xác nhận trước khi chạy

Dùng host staging được chủ dự án chỉ định với PostgreSQL/pgvector riêng, tài khoản migrator và API riêng, nguồn bí mật của môi trường và media volume bền. Cố định image digest sau khi build và scan. Compose hiện hữu là cấu hình phát triển. Các lệnh dưới đây dùng cho đóng gói và kiểm tra, với thao tác migration tách riêng. Việc bật lưu lượng production cần duyệt.

## Đóng gói

```powershell
Set-Location C:/AI-FLOWER/frontend
npm.cmd ci
node --test
npm.cmd run build
Set-Location C:/AI-FLOWER
docker build --tag ai-flower-api:release-candidate backend
```

- Cùng origin dùng `/api/v1`. Reverse proxy chuyển `/api/v1`, `/media`, `/health`, `/ready` về FastAPI. Giữ WebSocket upgrade trên API realtime. Host phục vụ `frontend/dist`, có cache cho asset có hash, trả 404 khi asset thiếu, và fallback `index.html` cho route SPA như `/seller` hay `/checkout`.
- Tách origin đặt `VITE_API_BASE` chứa URL HTTPS API và hậu tố `/api/v1` lúc build. Backend đặt `CORS_FRONTEND_ORIGINS` là danh sách origin HTTPS của frontend, phân cách dấu phẩy, không thêm slash. Bản build mặc định để biến này trống trong phương án cùng origin. Key và DSN chỉ tồn tại phía backend.
- `APP_ENV=production` yêu cầu PostgreSQL và chặn simulator, mock vận chuyển, OTP sink demo và CORS phát triển. Dùng TLS ở proxy, giới hạn kích thước request phù hợp multipart, áp rate limit auth/quote, che đường dẫn truy vấn nhạy cảm và header auth trong log. Theo dõi lỗi 5xx, saturation pool DB, độ trễ provider, queue điều phối và sai lệch sổ ví.
- Mount `MEDIA_ROOT` bền. Chuyển `/media` qua handler FastAPI hiện có để giữ phân quyền ảnh riêng. Kiểm tra tải lại ảnh sau restart với cùng volume.

### Cấu hình staging

Áp dụng cùng image digest, proxy, worker, phiên bản PostgreSQL/pgvector và quyền như đích dự kiến. Dùng hostname HTTPS, DB, media, tài khoản thử và nguồn bí mật riêng của staging. [Compose staging](../backend/compose.staging.yaml) định nghĩa API nội bộ trên network cùng proxy TLS, volume media đã cấp, healthcheck readiness, `APP_ENV=production` và số worker cấu hình được. Cấp `FLOWER_STAGING_API_IMAGE`, `FLOWER_STAGING_NETWORK`, `FLOWER_STAGING_MEDIA_VOLUME` và `FLOWER_STAGING_RUNTIME_ENV` để ánh xạ đích. Nạp JWT/OTP cùng DSN từ secret store vào runtime, giữ cùng đường dẫn mount cho mọi worker.

Dùng `VITE_API_BASE=/api/v1` cho cấu hình cùng origin. Với origin tách riêng, build frontend với API staging và đặt đúng `CORS_FRONTEND_ORIGINS`. Khi cấp key Route v4 qua secret store, chỉ bật `ROAD_DISTANCE_PROVIDER=vietmap` trên staging để chạy nghiệm thu. Chọn môi trường thử của đối tác vận chuyển/thanh toán đã được cấp và chặn kết nối nhầm production.

Vận hành dùng `GET /api/v1/admin/routing-locations/{kind}/{subject_id}` để lấy địa chỉ, tọa độ và fingerprint hiện thời. Sau khi đối chiếu điểm ghim với số nhà, ngõ/hẻm hoặc điểm nhận thực tế, dùng `PUT` với `fingerprint` và `evidence_reference`. Dùng `DELETE` để thu hồi. `kind` là `shop` hoặc `customer-address`. Địa chỉ chưa rõ cần xác nhận lại. Ticket đối chiếu lưu nơi có phân quyền. Khi sửa địa điểm lấy hàng sau khi đặt, vận hành xử lý đơn đang mở theo luồng ngoại lệ hiện có trước khi giao lại. Duyệt địa điểm mới cấp revision mới và giữ địa điểm lấy hàng của kiện cũ ở trạng thái chờ xử lý.

## Schema, sao lưu và khôi phục

CLI hiện tại chỉ hỗ trợ đích DEV loopback được xác minh có tên bắt đầu `ai_flower_dev_`. Thực hiện từ môi trường đã được cấu hình danh tính đúng. Kế hoạch migration đích phải được duyệt riêng, gồm baseline duy nhất, dry-run trên bản sao và quyền writer rõ ràng.

```powershell
Set-Location C:/AI-FLOWER/backend
python -m app.schema_upgrade --dev-database-name ai_flower_dev_release
```

Với bản phát hành này, thêm [migration xác minh vị trí và quote dùng một lần](../backend/migrate_routing_release_gate_postgresql.sql) và [migration lưu lượt điều phối](../backend/migrate_dispatch_route_claims_postgresql.sql) vào pipeline trước khi khởi động API mới. Kiểm quyền đọc/ghi của vai trò API trên `routing_location_approvals`, `delivery_quote_redemptions` và `dispatch_route_claims`. Giữ các bản ghi mới khi rollback ứng dụng sau khi đã xác nhận phiên bản cũ đọc được schema.

Trên staging, sao lưu bằng vai trò backup qua PG service đã cấu hình và lưu media đồng bộ theo cửa sổ tạm dừng ghi. Thử restore vào một đích riêng đã được phê duyệt, rồi so foreign key, số dòng, sổ ví, media và trạng thái điều phối. Giữ cùng đường dẫn `MEDIA_ROOT` trong tiến trình phục vụ vì chứng từ giao hàng hiện lưu đường dẫn tuyệt đối. Kiểm tra URL ảnh công khai, xác thực đọc ảnh riêng và checksum sau restart. Dùng service kết nối riêng cho bản sao và tránh nhúng mật khẩu vào dòng lệnh.

```powershell
pg_dump --dbname=service=ai_flower_staging_backup --format=custom --file=flower-staging.dump
pg_restore --dbname=service=ai_flower_staging_restore --single-transaction --exit-on-error flower-staging.dump
```

### Audit kiện lịch sử

Cấp `AUDIT_DATABASE_URL` qua secret store cho vai trò chỉ đọc trên snapshot đã duyệt. Chạy `python backend/audit_legacy_delivery.py` để đếm kiện thiếu phiên bản xác minh điểm lấy. Thêm `--limit 100` khi cần ID để đối soát. Audit trả nhóm chưa lấy hàng, đang giao và đã đóng. `review_recorded` cho biết có sự kiện xem xét lịch sử. Hệ thống vẫn kiểm lại hiệu lực phê duyệt khi phân công hoặc lấy hàng.

Chỉ xem xét các kiện chưa lấy. Xác minh địa điểm lấy của chính kiện cũ bằng hồ sơ gốc hoặc xác nhận thực địa với Seller. Đối chiếu địa chỉ giao đã lưu của khách với snapshot của kiện và xác minh tọa độ hai đầu qua API quản trị. Sau đó gọi `PUT /api/v1/admin/delivery-jobs/{job_id}/legacy-routing-attestation` với `address_id`, `pickup_fingerprint` và `evidence_reference` của hồ sơ. Chạy lại cùng dữ liệu giữ một sự kiện. Kiện đang giao và đã đóng chỉ kiểm kê. Nếu hai địa chỉ không khớp hoặc thiếu hồ sơ, để kiện chờ và xử lý ngoại lệ với điều phối.

### Diễn tập recovery

1. Ghi thời điểm bắt đầu gián đoạn, DB snapshot/WAL position, bản media, digest ứng dụng và watermark callback/queue trong UTC. Khoanh vùng cổng ghi tại ingress, dừng API writer và worker bên ngoài, chờ các transaction đang chạy kết thúc. Giữ dữ liệu nguồn và nhật ký các giao dịch phát sinh sau checkpoint.
2. Restore DB sang đích mới, khôi phục media đồng bộ tại cùng `MEDIA_ROOT` và kiểm toàn vẹn. Khởi động với `RECOVERY_MODE=true` trên network kiểm tra. Chế độ này dừng worker tích hợp, trả readiness 503 và trả 503 kèm `Retry-After` cho callback. Giữ callback trong hàng đợi bền có sẵn hoặc yêu cầu replay từ đối tác khi hợp đồng hỗ trợ. Chỉ đóng cổng bằng proxy khi đối tác vẫn ghi nhận thông báo thất bại.
3. So sổ ví, số tiền, idempotency key, mã giao dịch và callback ID giữa nguồn sau checkpoint, đích và báo cáo đối soát. Replay callback nguyên bản theo ID và thứ tự đã xác nhận. Đối chiếu booking Grab lịch sử với đối tác qua `merchantReference=seller-order-{id}`. Khoản tiền hoặc kiện lịch sử chưa rõ kết quả giữ trạng thái đối soát.
4. Khởi động một tiến trình worker cùng API trên network kiểm tra sau khi xác nhận mức toàn vẹn, tắt `RECOVERY_MODE` và chạy lại callback, hết hạn offer, hàng `SEARCHING_DRIVER` và scheduled job. Kiểm một lần chuyển trạng thái, thu/hoàn đúng tiền, timeout/retry không giữ kết nối DB và backlog giảm. Chỉ mở ingress sau smoke, kiểm quyền ảnh riêng và phê duyệt đối soát.

RPO đo từ checkpoint DB/media nhất quán cuối tới khi ngắt ghi, kèm số lượng và giá trị giao dịch cần đối soát. RTO đo từ khi gián đoạn tới khi đạt readiness, hoàn tất diễn tập callback/worker và có quyết định mở ingress. Ngưỡng đề xuất cho diễn tập đầu là **RPO 15 phút, RTO 60 phút**, cần chủ dự án phê duyệt. Tiêu chí bắt buộc là xác định đủ các giao dịch sau checkpoint và không ghi trùng tiền khi resume. Nếu chỉ restore DB, thiếu media cùng mốc hoặc còn chênh ledger, giữ recovery mode và quay về đích dự phòng đã được kiểm chứng. Các số đo local chỉ áp dụng cho dữ liệu dùng một lần.

## Smoke tại đích

`GET /health` trả liveness. `GET /ready` kiểm tra truy vấn DB và trả 503 không kèm thông tin kết nối nếu không sẵn sàng. Trước chuyển lưu lượng thử tuyến checkout, đăng nhập sau refresh, asset MIME, API JSON 404, upload/download media, quyền ảnh riêng, CORS preflight, payout/refund và chuyển trạng thái giao. Chỉ công bố kết quả gắn với host, digest và phiên bản cơ sở dữ liệu đã chạy.

```powershell
Invoke-RestMethod "$env:FLOWER_STAGING_ORIGIN/health"
Invoke-RestMethod "$env:FLOWER_STAGING_ORIGIN/ready"
```

Đặt `FLOWER_STAGING_ORIGIN` là origin HTTPS đã được cấp. Lệnh smoke này đọc hai trạng thái trên staging. Ma trận smoke đích gồm Customer product → cart → checkout → order, Seller add/edit → inventory → order → COD và Admin delivery/SLA → COD → refund. Đối chiếu đường xe máy/ETA, tổng từng kiện, sổ ví, trạng thái Payment và nhật ký sau các lượt tranh chấp. Với database sạch dùng một lần cục bộ, chạy `python backend/tests/integration/run_disposable.py --restore-check` để lặp lại bằng chứng migration, concurrency và restore database/media cùng checkpoint.

### Smoke HTTPS sau triển khai

Cấp origin staging, artifact digest, DNS/TLS và hai ảnh kiểm thử đã biết tồn tại. Dùng DB, media volume, service account, secret store, callback ingress và log sink riêng của staging. SRE đối chiếu danh tính DB và network trước migration, đăng nhập và ghi dữ liệu. Allowlist egress chỉ tới sandbox và các đầu mối thử đã duyệt. Cấu hình CORS theo origin frontend chính xác. Giữ API nội bộ sau proxy TLS, không công bố cổng DB.

```powershell
python backend/verify_staging.py --public-media /media/release-public.png --private-media /media/delivery_photos/release-private.png
```

Nếu tách API origin, dùng thêm `--api-origin` với HTTPS origin API staging đã cấp. Script chỉ gửi GET và OPTIONS tới các origin chỉ định, kiểm TLS, JSON health/readiness và 404 API, refresh SPA, MIME asset, CORS preflight và phân biệt mount ảnh công khai/riêng. Sau đó chạy kịch bản đã xác thực để đọc ảnh riêng bằng API đúng quyền, thử upload từ trình duyệt và xác minh ảnh vẫn đọc được sau restart. Một lần 404 của đường dẫn chưa từng tồn tại chưa đủ chứng minh quyền riêng tư. Theo dõi `/health`, `/ready`, lỗi 5xx, tuổi queue, pool DB, booking Grab chờ đối soát và lỗi callback. Kiểm gửi thử cảnh báo tới trực vận hành, loại token, query secret và nội dung cá nhân khỏi log.

### Kiểm kê Grab trước cutover

1. Đóng đường POST tạo booking trên ingress trong suốt cutover và rollback, dừng phiên bản cũ có thể gọi outbound. Bản ứng dụng mới trả 410 tại đường cũ. Loại `DELIVERY_PROVIDER`, `GRAB_CLIENT_ID`, `GRAB_CLIENT_SECRET`, `GRAB_BASE_URL` khỏi cấu hình cấp secrets khi triển khai. Giữ chặn egress tạo booking cả khi rollback ứng dụng.
2. Dùng bản sao PostgreSQL được duyệt, cấp `AUDIT_DATABASE_URL` chỉ đọc. Chạy lệnh kiểm kê sau rồi lấy tất cả các trang bằng `--after-id` theo `next_after_id`. Báo cáo đếm active, chưa có booking ID, cần review, đã đóng và callback chưa gắn. Lưu danh sách theo ID trong hồ sơ vận hành. [Công cụ audit](../backend/audit_legacy_delivery.py)

   ```powershell
   python backend/audit_legacy_delivery.py --grab-bookings --limit 100
   ```

3. Với kiện có booking ID đang chạy, đối chiếu trạng thái và COD theo hồ sơ đối tác. Giữ `GRAB_WEBHOOK_SECRET` và ingress callback có chữ ký cho nghĩa vụ còn mở. Callback chỉ áp dụng cho ID liên kết sẵn và theo các kiểm tra chống trùng, thứ tự, xung đột và hoàn tiền hiện có. Kiện mâu thuẫn, đã có tài xế nội bộ hoặc chưa có booking ID được đối soát thủ công theo mã `seller-order-{id}`, giữ nguyên booking, tồn và sổ ví trong khi chờ. Các thao tác hủy của Customer/Seller/Admin và phân công nội bộ bị chặn với kiện Grab chưa xác định.
4. Các kiện đã đóng và sự kiện giữ để đọc và phục vụ audit. Chỉ thu hồi webhook secret và tắt ingress sau khi người phụ trách ký kết quả kiểm kê và xác nhận hết nghĩa vụ. Trước mọi sửa dữ liệu phải có hồ sơ từ đối tác, người chủ nghiệp vụ duyệt, checkpoint và phương án đối soát tài chính. Việc này không yêu cầu tạo booking sandbox mới.

### Smoke đội giao hàng nội bộ

Seller đánh dấu chuẩn bị và sẵn sàng, Admin có thể phân công qua màn hình hiện có, tài xế nhận cuốc, gửi ảnh lấy/giao và thực hiện COD nếu có. Kiểm giới hạn ba kiện, SLA 120 phút và audit trên Admin. Chạy ca lỗi có ảnh gọi/hoàn hàng và đối soát khoản ứng trước khi hoàn ví. Thử từ chối hoặc hết hạn offer trước pickup, worker tìm lại mà không đặt lại SLA. Kiểm endpoint booking cũ trả 410, mặt Buyer/Seller/Admin vẫn đọc được một kiện Grab cũ trong khi đơn mới đi đội nội bộ. Dùng cấu hình VIETMAP riêng sau khi live gate được duyệt.

Live smoke một tuyến đã đạt bằng key backend và dữ liệu checkout cô lập. Tiếp tục đối chiếu tuyến, quota và cấu hình trên staging trước mở production. Dùng `--env-file` với file dotenv đã được quyền đọc nếu shell chưa nhận biến key, tránh in nội dung file hoặc URL có query key. [Bằng chứng và lệnh VIETMAP](ROUTING_TEST_EVIDENCE.md)

### Recovery và PITR

Backup DB gồm đơn, Payment, ledger ví/COD, chứng từ, khóa checkout/quote, dấu vết Grab và queue/claim của worker. Cùng checkpoint lưu manifest/version ảnh công khai, ảnh riêng và metadata đường dẫn. Lưu digest ứng dụng, phiên bản schema, phiên bản bí mật từ secret store, mốc callback và báo cáo đối tác trong nơi có phân quyền. Tách quyền backup và phục hồi, giữ nguồn bất biến cho đến khi đối chiếu xong.

Nếu chu kỳ snapshot phối hợp DB/media không đáp ứng RPO được duyệt, dùng base backup và WAL liên tục hoặc PITR do dịch vụ quản lý. `pg_dump` dùng cho phục hồi logic. PITR dùng base backup, WAL liên tục và timeline phù hợp. Dùng mốc khôi phục chung với phiên bản media. RPO toàn hệ thống tính theo checkpoint phối hợp cuối cùng. [PostgreSQL 16 continuous archiving](https://www.postgresql.org/docs/16/continuous-archiving.html)

```sql
SHOW wal_level;
SHOW archive_mode;
SELECT archived_count, last_archived_time, failed_count, last_failed_time FROM pg_stat_archiver;
SELECT pg_is_in_recovery();
```

Với dịch vụ quản lý, dùng cửa sổ restore thực tế và nhật ký backup/WAL do dịch vụ cung cấp. Kiểm chuỗi WAL và thử khôi phục vào clone mới tới thời điểm trước lỗi, giữ writer/callback chặn và phối hợp worker như phần diễn tập. Chỉ đo RPO/RTO staging với kích thước và lưu lượng đại diện, có xác thực ảnh và đối soát tài chính. Mốc 15/60 phút là đề xuất để giới hạn lượng giao dịch phải truy hồi và dành thời gian xử lý trong SLA giao tiêu chuẩn 120 phút. Nếu đã tiêu thụ phần lớn thời hạn của kiện hoặc còn chênh lệch tài chính, SRE báo chủ vận hành để quyết định dừng/mở và xử lý các kiện bị ảnh hưởng.

### Bằng chứng bên ngoài cần nộp

- **Routing** · Cấp key Route v4 cho staging và các cặp tọa độ công khai đã kiểm tra thực địa. Ma trận đề xuất gồm hai bờ sông Sài Gòn qua khu Bạch Đằng và Thủ Thiêm, hai hướng trên một đoạn một chiều ở trung tâm Hà Nội, tuyến hai bờ sông Hàn ở Đà Nẵng kèm cửa sổ hạn chế hợp lệ nếu có, và một địa chỉ trong hẻm. Mỗi ca cần hướng, giờ UTC+7, phạm vi km/phút đối chiếu độc lập và nhận xét về đường được phép cho xe máy. Chạy [script live](../backend/verify_motorcycle_routing.py) với bốn tọa độ, `--departure-at`, `--distance-meters` và `--duration-seconds`. Với địa chỉ nghiệp vụ chỉ lưu ID và kết quả trong bằng chứng dùng chung. [Hợp đồng Route v4](https://maps.vietmap.vn/docs/map-api/route-version/route-v4/)
- **Thanh toán và callback** · Cấp sandbox, hợp đồng ký trên raw body, định danh giao dịch, thứ tự/thời điểm, retry, webhook replay và luồng đối soát. Thử chữ ký sai, payload sửa với cùng ID, retry sau 503, đến sai thứ tự và thu/hoàn đồng thời. Grab nội bộ có bộ test ký và replay. API thanh toán ngoài vẫn trả 503 cho đến khi có hợp đồng để triển khai và nghiệm thu.
- **Staging và giám sát** · Cấp HTTPS origin, image digest, Postgres/pgvector, vai trò API/migrator/backup, media bền và nơi nhận cảnh báo. Kiểm `/health` và `/ready` riêng, theo dõi tuổi queue/claim, 503 và thời gian lỗi route, pool DB, callback trùng/chờ duyệt và số tiền lệch. Cần chứng minh cảnh báo tới đúng người và diễn tập chuyển sang recovery.

### Thiết bị thật

Chạy từng bước trên Safari/iPhone và Chrome/Android. Ghi mẫu máy, OS/browser, chiều màn hình, digest, thời điểm và kết quả. Chỉ dùng ảnh và tài khoản thử. Lưu ảnh/video, mã lỗi hoặc request ID khi có sai khác.

1. Đăng nhập, refresh route lồng và kiểm trạng thái phiên. Đăng xuất, quay lại trang bảo vệ và xác nhận chuyển về đăng nhập.
2. Seller Add/Edit Product, chọn danh mục, ảnh từ camera và thư viện, mạng chậm, gửi lại và refresh kiểm dữ liệu giữ đúng. Thử input/select/textarea, bàn phím, dialog và lô tồn.
3. Customer thêm vào giỏ, sửa số lượng, checkout, chọn địa chỉ và phương thức Wallet/COD, xem trang thanh toán. Kiểm đúng tổng và phương thức tạm khóa không hiện. Đăng lại sau refresh và kiểm một đơn đúng ledger.
4. Theo dõi đơn, refresh và phục hồi sau mất mạng. Kiểm trạng thái, ảnh đúng quyền và khả năng cuộn.
5. Admin/Seller dashboard trên mobile, mở menu, dialog, chứng từ và ảnh. Thử sticky/fixed, vùng an toàn, thanh trình duyệt mở/thu, xoay màn hình và kiểm không tràn ngang.


### Marketplace dated-stock rollback prerequisite (15/12/2026, TEST source only)

The new material/sale-date/calendar migrations do not by themselves make old Backend images compatible. After SAME_DAY or dated lots are written, Backend7aa6/47a32 can ignore sale_date and admit an unknown sale mode. Do not reopen writers on those images against new inventory data. Before an approved production change, rehearse a compatible rollback build or an explicitly reconciled isolated restore, including DB/media checkpoint and every newer business transaction. Keep booking, callbacks, background jobs and other writers frozen until the app/data invariant is proven. SQL down migrations intentionally refuse removing existing dated/material or calendar-audit history. No production maintenance, migration, restore or deploy is authorized by this development note.

Carrier checkout adds globally mapped ProductVariant.shipping_method and SellerOrder.fulfillment_method plus immutable manifests. Current migration/activation is Commercial TEST only. New Backend ordinary reads therefore cannot be assumed compatible with unchanged Academic/LIVE schemas. Before any approved target release, certify additive schema/read compatibility and the complete external payment/receipt/refund/ledger lifecycle; route hiding alone is insufficient. Down refuses retained external SKU/order/manifest history. Old-image rollback must preserve these rows and remain writer-frozen until a compatible build/state is proven. This note grants no deployment or migration permission.


TEST carrier lifecycle adds immutable shipment events and an optional shipment-event FK/source constraint on the existing notification inbox. OperationNotification.external_event_id is globally mapped: ordinary inbox reads require additive schema compatibility even with external routes hidden. Existing Admin notices remain audit-sourced. New event/notification history cannot be erased by rollback; old image compatibility must be qualified under writer freeze. Seller reports do not authorize settlement, stock returns or refunds. No LIVE/Academic migration, deployment, maintenance or guard enablement is approved by this note.


TEST carrier stock issues require the existing verified-costing tables before the exclusive external-handoff FK extension can be applied. The conditional bootstrap does not create a substitute costing schema; BATCH handoff stays503 while proof prerequisites are absent. Immutable OrderItem allocations and deferred issue/release checks preserve actual lots, costs and cancellation evidence. New column/constraints/triggers must be qualified together, including runtime ACLs and legacy internal inserts. Down refuses retained external issue history; no destructive rollback, history rewrite, paid refund or settlement enablement is authorized. Original runbook bytes/line endings are preserved.


TEST carrier claims add private encrypted document and append-only inspection/decision tables, a third explicit notification source and an external inspection FK on existing inventory movements. Global ORM notification reads require the new additive column even if TEST routes are hidden; unchanged LIVE/Academic schema compatibility is unqualified. Existing2581 event CHECKs are explicitly upgraded for RECEIVE_DISPUTED with retained history; old DDL/history upgrade is rehearsed. BATCH returns use verified movements, not issue rewrites/reservation release; expired GOOD inspections record waste and retain original evidence. Keep the configured encryption key backed up with approved secret handling and verify decrypt/context/checksum during isolated restore; never publish private proof bytes as media. A claim decision is not a completed refund or payout. Down refuses retained evidence; compatible rollback and full writer/callback/job freeze are still required. No maintenance, migration, deployment, secret/guard or domain change is approved by this TEST note.


### Marketplace M2 original-channel finance slice (15 December 2026, TEST only)

The unreleased finance extension after3090cd4 adds20261215_external_finance.up.sql/down.sql and updates the existing external claim/lifecycle proof functions. It reuses existing FinancialCase, SellerSettlement, WalletTransaction and private claim documents; no provider/payout/guard activation is included. PostgreSQL readiness requires the exact enabled proof/history guards and individual runtime privileges; partial schema fails503. Post-handoff goods refunds remain closed pending approved allocation policy; pre-handoff full original-payOS cancellation and evidence-bound freight refunds are the bounded qualification scope.

Apply only on the disposable verified TEST described by the receipts. No LIVE/Academic migration, secret change, writer opening or deployment is approved. The down operation refuses retained carrier financial history and deliberately retains additive safety guards even when empty. Do not remove proofs or roll back to an older carrier writer that lacks the finance/claim closure contract. A future operational rollback needs full writer/callback/background freeze and a qualified compatible image/state or approved isolated restore; existing production checkpoint/BL173/security/approval gates remain unchanged.


### M2 refund reservation/execution compatibility — 16 December 2026, TEST only

The approved original-unit allocation policy supersedes the earlier pending-policy note only on verified disposable TEST. The existing finance migration now additionally requires immutable external_refund_verifications, exact runtime SELECT/INSERT-only ACLs, original-pricing deferred proof and audited execution-state guards. Private original-payment-bound MANUALLY_VERIFIED_TEST records are synthetic acceptance, not certified provider execution. No payment/Wallet/payout guard is opened.

An approved future checkpoint/isolated restore must preserve FinancialCase intent/unit plans, PENDING/UNKNOWN holds, immutable verification and original-channel references, claim documents plus the existing encryption key under the approved key-custody procedure. Retain voucher/loyalty budgets, Seller recovery/debt and all stock/cost-basis histories. Verify decrypt/context/checksum and original payment/ledger totals; never release an UNKNOWN hold to make restoration appear consistent. Preserve exact source/schema/image compatibility: old images do not implement these reservation, receipt and economic funding invariants. Rollback remains fully writer/callback/background-job frozen until a compatible reviewed build or reconciled isolated restore is qualified. Do not delete proofs, run destructive down migrations, replay a transfer blindly or claim approval equals successful refund. Production checkpoint/BL173/fresh security/exact-SHA images and separate maintenance approval still block release. No LIVE/Academic operation is authorized by this note.


### Non-BATCH physical proof and local image admission (16 December2026, TEST)

Any approved future checkpoint/isolated restore must retain external_nonbatch_returns and its original Admin inspection/authorization/handoff/item source, immutable quantity/disposition and actual stock delta, in addition to the prior financial/stock/cost proofs. Restore/reconcile known VARIANT stock separately from PRE_ORDER capacity; missing COGS stays UNKNOWN. Exact SECURITY DEFINER owner/search_path, runtime SELECT-only ACLs, original claim guards and receipt/closure functions must be qualified together. The down script refuses retained proof. An old batch-only writer/browser is not a compatible rollback merely because the schema is additive. Keep all writers/callbacks/background work frozen until a reviewed compatible build/state or reconciled isolated restore is proven.

Image rejection adds a pinned local semantic prototype/policy namespace with no paid provider or database migration. Do not change a policy qualified flag, prototype hash or validation/holdout evidence to make a rollback appear certified. It does not replace business eligibility, auth or financial gates. Legacy environments without the classifier return empty ambiguity. Neither UI review nor synthetic provider observations authorize LIVE/Academic migration, guard activation, domain change, payment, maintenance or cutover.


### 17 December 2026 — unreleased TEST community rollback constraint

M3 is opt-in Commercial TEST only; default flagFalse and LIVE/Academic activation is rejected. This note grants no deployment, maintenance or migration permission. The old7aa6 candidate/image pair and LIVEb8 stay unchanged.

Turning the flagOFF on NEW code preserves schema/guard footprints and refuses follower-only codes503; it does not erase audience/follow/save history. Older code such as7aa6 lacks that enforcement, so an image-only rollback against a TEST DB containing active follower publications is NOT qualified. Do not drop the new tables/guards or reinterpret codes as ordinary to achieve rollback. A future shared-TEST rollout must first qualify a coherent DB/media checkpoint/isolated restore or another reviewed compatibility plan while the older writer remains disconnected. Disposable-fixture teardown remains restricted to its exactly verified owned target. Immutable order/refund/ledger/funding history must never be rewritten. Production rollback/cutover still requires the existing release gates and separate Owner operational approval; none was requested or performed here.

### Voucher cước nội thành payOS trên Commercial TEST

Áp dụng cặp migration `20261220_local_shipping_payos_test` sau chuỗi migration Commercial TEST hiện có. Chức năng chỉ hiện khi có bảng và trigger kiểm chứng, luồng tài chính một Admin và đối soát được bật. Chứng nhận trên PostgreSQL 16 phải kiểm receipt, quyết toán, bút toán ví, Driver earning, hủy/hết hạn, hoàn và đảo tài trợ. Các ca hiện dùng fixture và provider mô phỏng trong mạng cô lập.

Down migration từ chối xóa khi đã phát hành chính sách mới. Khi dữ liệu mới tồn tại, diễn tập rollback trên bản restore cô lập với checkpoint và bảo toàn lịch sử trước khi đề xuất thay đổi vận hành. Quy trình thay đổi Production vẫn cần BL-173, readiness, freeze/drain, chứng nhận đúng image digest và chấp thuận riêng của Owner.

### Chứng nhận candidate Production và phục hồi dữ liệu

Owner chọn đúng branch chứa workflow và gửi kèm full SHA. Full certification chạy khi SHA dispatch trùng commit checkout. Duyệt riêng lần dispatch với publish_hotfix=false. GHCR và post-pull chỉ chạy trong lượt riêng đã duyệt phạm vi xuất bản. Dùng runner chuẩn, kiểm ngân sách Actions artifact trước dispatch và kiểm lại trước khi duyệt upload cặp archive để publication. Metadata vulnerability DB phải đáp ứng thời hạn cấu hình hiện hành.

Duy trì danh sách service và mount đã đọc từ Railway. Kiểm PostgreSQL/storage và media ở đích riêng với dữ liệu dùng một lần. Diễn tập restore logic xác minh số dòng, tổng sổ ví, constraints, hash ảnh public/private, readiness, replay callback và một lần worker xử lý. Khi có approval vận hành, checkpoint Production cần chốt UTC và WAL, số liệu DB/media, image pair đang chạy, watermark payment/booking, outstanding receipts, hàng đợi, role đọc/ghi và danh sách worker theo mỗi đích. Ngừng phát hành link mới rồi drain writer theo phê duyệt. Xác nhận khả năng tiếp nhận hoặc replay các callback cho attempt đang mở. Chỉ chuyển traffic sau readiness, BL-173 và đối soát. Khoanh vùng lưu lượng khi rollback cả hai image và giữ writer cũ ngoài schema chưa được chứng minh tương thích. Dùng bản restore cô lập thay cho down migration phá lịch sử. [Railway volume backups](https://docs.railway.com/volumes/backups)

### Phiếu checkpoint Production trước khi đổi cặp image

- Owner phê duyệt cửa sổ và ngân sách 0 USD trước các thao tác vận hành. Ghi hai digest đang phục vụ, revision OCI, role DB, phiên bản schema, mount media, cổng mạng, watermark Order/Payment/receipt và lease worker so với giờ UTC. Đo dung lượng và thời gian backup. Dùng nơi lưu mã hóa hiện có đã được duyệt, xác minh đủ chỗ cho backup và restore riêng.
- Sao lưu PostgreSQL bằng role backup đã được duyệt, theo checkpoint WAL hoặc bản logical nhất quán. Sao lưu media tại cùng mốc ghi đã được điều phối. Lưu manifest đường dẫn và checksum, metadata của bản dump, watermark và audit theo quyền riêng. Mã hóa DB và media bằng cơ chế backup đã duyệt. Giữ khóa tách khỏi dữ liệu, test giải mã bằng người đủ quyền và đối chiếu SHA-256 của ciphertext, dump và tệp media từ manifest. Giữ log chung ở metadata, không đưa dữ liệu khách hoặc khóa vào hồ sơ.
- Restore vào PostgreSQL và media cục bộ cô lập, tắt egress provider và worker mặc định. So schema, quyền runtime/migrator, constraints, tổng sổ cái, tồn và giữ chỗ, giao dịch đã đối soát, hồ sơ hoàn chưa xác định, Driver earnings và các tệp public/private. Đo RPO/RTO của bản sao bằng kích thước thật đã được duyệt. Dùng fixture restore trước cho quy trình, dùng chính bản backup cùng watermark để đóng cổng Production.
- Khi cutover được duyệt, khóa phát hành link mới và ghi nhận attempt còn mở. Drain worker, xác minh lease hết hạn và kiểm hàng đợi. Đối chiếu cơ chế retry hoặc replay callback theo mã giao dịch. Kiểm BL-173 bằng lặp thay cặp image trên môi trường được duyệt, thu chuỗi HTTP và thời điểm Ready để xác định 502/readiness trong thời gian bàn giao.
- Nếu readiness lỗi, BL-173 tái hiện, có sai lệch tiền hoặc thiếu receipt, giữ điều phối ghi ở trạng thái dừng đã duyệt. Rollback cả hai image về cặp digest đã ghi sau khi xác minh schema tương thích. Nếu writer cũ không tương thích, chọn cặp tương thích đã được chứng nhận hoặc restore cô lập kết hợp sổ các sự kiện phát sinh sau watermark. Đối chiếu bằng biên nhận và replay idempotent trước khi mở traffic. Giữ riêng các giao dịch chưa xác định kết quả ngân hàng để tránh chuyển hoặc ghi bút toán lần hai.

### Pilot payOS giới hạn trên aiflower.id.vn

Chỉ dùng cấu hình LIVE sau khi bản tương ứng đã qua TEST cô lập bằng provider mô phỏng, qua cổng phát hành và có từng phê duyệt dưới đây. Giữ operational guard bật. Phạm vi gồm một Customer, một Shop, một SKU, số lượng một và một suất dùng một lần. Backend tính tổng VND nguyên từ giá và cước thực tế. Owner duyệt đúng tổng đó trước khi mở pilot. Mức tối thiểu của payOS là 2.000 VND. Giữ public payOS, Wallet, payout và Seller funding đóng. Pilot nằm ngoài voucher cước và luồng hoàn cước BL-320. Nếu phát sinh nghĩa vụ hoàn tiền, dừng pilot và chuyển hồ sơ sang quy trình tài chính đã được duyệt, với bằng chứng, nguồn tiền và quyền duyệt đầy đủ.

Kiểm tra danh mục và khả dụng chỉ đọc trước khi chọn SKU. Danh mục cho biết giá bán và tồn niêm yết. Phí giao và tổng thanh toán cần báo giá từ phiên Customer có dòng giỏ và địa chỉ đã xác minh. Giữ A đóng đến khi Owner chọn một phương án và duyệt báo giá thực tế. Phiếu duyệt ghi Shop, SKU, số lượng một, phương thức giao, tham chiếu địa chỉ đã xác minh, ngày/khung giờ, tiền hàng, cước, tổng VND và thời điểm hết hiệu lực. Dùng biểu phí và giá thương mại hiện hành. [Hồ sơ vận hành ngày 30/11](FINAL_RELEASE_OPERATIONS_2026-11-30.md)

Với candidate đã đạt cổng và được duyệt mở pilot, vận hành lưu phiếu duyệt dưới `PAYOS_LIMITED_LIVE_QUOTE` cùng allowlist Customer/SKU. Giữ ID địa chỉ, revision của điểm lấy và địa chỉ nhận, thời điểm hết hạn có múi giờ và từng thành phần tiền trong cấu hình nội bộ. Dùng báo giá COD của cùng giỏ và phương án giao để đối chiếu trên phiên Customer được duyệt khi A còn đóng. Vai trò vận hành kiểm hai revision từ hồ sơ xác nhận nội bộ trước khi lập phiếu. Migration `20261223_limited_live_payos_approval` bổ sung snapshot bất biến cho lần dùng suất. Các hàng pilot 2.000 VND đã tồn tại giữ số tiền gốc. B và C đối soát theo snapshot đã lưu khi A đóng hoặc cấu hình mới đổi. Down migration từ chối khi đã có snapshot báo giá mới hoặc giao dịch theo tổng mới.

| Quyền | Phạm vi vận hành |
| --- | --- |
| A. Phát hành link | Cấp một lần cho Order pilot theo báo giá Owner đã duyệt. Backend tính lại trước khi tạo Order và kiểm lại điều kiện trước khi cấp link. Nếu hết hạn, sai giá, sai cước, hết tồn hoặc phương án giao thay đổi, giữ A đóng và trình báo giá lại. Retry cùng idempotency key có thể lấy lại Order hoặc link đã lưu. Kết quả gọi payOS chưa rõ cần đối soát attempt gốc. Hủy, hết hạn hoặc đổi cấu hình vẫn giữ suất đã tiêu thụ. |
| B. Nhận webhook | Giữ endpoint của đúng kênh hoạt động cho giao dịch đã phát hành. Chỉ ghi nhận sự kiện sau khi kiểm tra chữ ký, mã đơn, link, tiền tệ, số tiền và thẩm quyền của dữ liệu. Lưu ca đến muộn, sai số tiền hoặc chưa rõ vào luồng rà soát đã định. |
| C. Đối soát | Cho Admin có quyền tra cứu giao dịch đã tồn tại. Đối chiếu attempt, mã đơn payOS, link, mã giao dịch ngân hàng, số tiền và receipt. Quyền này chỉ xử lý attempt đã có. |

Sau khi một link được xác nhận, khóa A, giữ B và C theo phạm vi. Kiểm tra kết quả cấu hình bằng ca phát hành bị từ chối và ca callback lặp hoặc đến muộn qua TEST. Đối chiếu số Order, Payment, attempt và receipt với báo cáo TPS/MIS. Đối soát dùng số tiền và điều kiện của giao dịch đã lưu. Owner trực tiếp quét QR và thanh toán. Chỉ ghi đã thu khi receipt, trạng thái provider và sao kê cùng khớp. [Tài liệu webhook payOS](https://payos.vn/docs/du-lieu-tra-ve/webhook/)

#### Checkpoint và diễn tập đổi phiên bản

1. Sau khi được duyệt checkpoint, ghi cùng mốc UTC và WAL cho PostgreSQL và media. Bổ sung API/frontend digest đang chạy, phiên bản schema, số lượng và tổng theo nhóm Payment, attempt và receipt, khóa idempotency, tình trạng suất pilot, bản ghi báo giá đã duyệt, hàng đợi callback cùng thời hạn lease worker. Ghi tham chiếu kênh merchant và phiên bản secret dưới dạng định danh đã che. Kiểm hash của bản dump và media archive, rồi mở thử bản mã hóa trong môi trường cô lập bằng quyền phục hồi đã duyệt.
2. Restore cả DB và media vào PostgreSQL 16 cô lập, với kết nối merchant thật bị chặn. So schema, quyền, số dư, công nợ, tồn và reservation, lịch sử COD, payment cũ và hash media. Diễn tập migration trên chính mốc dữ liệu đã chọn, chạy lại kiểm tra schema và đủ ba tình huống trước khi mở pilot, sau khi tạo Order/Payment, sau khi provider mô phỏng đã xác nhận thu. Chứng minh giao dịch theo cả ngưỡng tối thiểu và báo giá cao hơn. Thử thay đổi cấu hình sau khi đã giữ suất. Chứng minh callback lặp, callback đến muộn và tra cứu sau khóa A vẫn bảo toàn số tiền và receipt. Thu RPO, RTO và danh sách giao dịch phát sinh sau checkpoint.
3. Sau phê duyệt cutover, giữ A đóng, chốt attempt đang mở, drain worker và xác minh lease hết hạn. Xác nhận đường xử lý webhook cho giao dịch đang mở hoặc cơ chế retry/replay đã diễn tập để đủ callback. Kiểm readiness API, frontend và BL-173 trong lượt thử đã được duyệt. Ghi quãng lỗi HTTP, thời điểm Ready và kết quả COD smoke. Chỉ mở pilot sau khi đối soát và phê duyệt riêng.
4. Nếu cần rollback sau khi tạo Order/Payment, khóa A và giữ toàn bộ Order, Payment, attempt, mã link, khóa idempotency, số tiền đã ghi, bản ghi báo giá được duyệt và suất đã dùng. Nếu ngân hàng đã ghi nhận thanh toán, lưu tham chiếu và bằng chứng đối soát, giữ nguồn DB mới hơn checkpoint và kiểm tra tính tương thích của cả hai image, schema, cấu hình, ingress B và đối soát C. Rollback Railway có thể khôi phục cả biến cấu hình cũ. Xác minh lại ba quyền sau đổi image. Chỉ chuyển traffic khi image đích đọc được số tiền đã lưu và xử lý được giao dịch đã phát sinh. Bản chỉ hỗ trợ pilot 2.000 VND cần bằng chứng tương thích riêng trước khi dùng cho giao dịch theo báo giá mới. Nếu chưa đủ bằng chứng tương thích, giữ A đóng, dùng bản có khả năng B/C khi an toàn, diễn tập phục hồi cô lập và đối chiếu đầy đủ các sự kiện sau watermark trước khi chuyển writer. Giao dịch chưa rõ kết quả giữ trạng thái chờ đối soát và suất vẫn bị khóa. [Railway deployment rollback](https://docs.railway.com/deployments/deployment-actions)

#### Phê duyệt và bằng chứng phát hành

| Phiếu Owner | Bằng chứng trước thao tác |
| --- | --- |
| 1. Push SHA | Full SHA, nhánh đích không deploy, remote hiện tại và diff đã review. |
| 2. Hosted CI | Cùng SHA, quota và chi phí đã xác nhận, dispatch ở chế độ chỉ chứng nhận. |
| 3. GHCR | Hosted CI đạt, hai OCI revision và digest khớp SHA, chi phí đã xác nhận. Ghi kết quả pull theo digest và runtime smoke. |
| 4. Checkpoint Production | Target, quyền backup, UTC/WAL, kho mã hóa, checksum, kế hoạch restore tách biệt và dung lượng hiện có. |
| 5. Cutover | Kết quả restore, migration rehearsal, BL-173, readiness, worker drain, cutoff và phương án rollback sau thu tiền. |
| 6. Mở pilot | Owner xác minh trạng thái kênh, tài khoản nhận, Free-100, webhook và hiệu lực credential trong dashboard. Đính kèm phạm vi Customer/Shop/SKU đã che, quyền A/B/C và báo giá còn hiệu lực do Owner duyệt. |
| 7. Một Order/link thật | Backend xác nhận lại đúng báo giá Owner đã duyệt, tổng tối thiểu 2.000 VND và còn đúng một suất. Ghi người phụ trách đối soát và phương án đóng A. Owner trực tiếp quét QR. |

Evidence manifest cần gắn SHA và checksum của full regression, kiểm thử Chrome/Edge qua API và PostgreSQL 16, independent review, kết quả Gitleaks/Trivy, OCI revision, digest runtime và post-pull. Xác minh metadata Go DB từ nguồn chính thức tại thời điểm chạy. Tuổi dữ liệu vượt 48 giờ tiếp tục chặn phát hành, kể cả khi các bước chuẩn bị khác hoàn tất. [Go vulnerability database](https://vuln.go.dev/index/db.json)


### Địa chỉ lấy hàng do Seller xác nhận

Áp dụng migration `20261224_seller_verified_pickup` bằng vai trò migrator trên đích Commercial đã xác minh và được duyệt. Dùng quy trình SQL có kiểm tra target, khóa thay đổi schema và checksum theo checkpoint. Sau đó kiểm quyền SELECT/INSERT của runtime, hai trigger bất biến, trigger khóa Shop và chức năng `check-schema` trước khi bật `COMMERCIAL_SELLER_PICKUP_CONFIRMATION_ENABLED`. Cờ mặc định tắt. Giữ điểm lấy hàng trên Shop. Mỗi Delivery mới lưu tham chiếu tới phiên bản địa chỉ đã dùng.

Seller tự xác nhận địa chỉ hợp lệ. Tài khoản vận hành xử lý riêng hồ sơ đã có cờ kiểm soát rủi ro. Nếu Shop còn kiện mở chưa có snapshot, giải quyết kiện theo hồ sơ hiện hữu trước khi đổi điểm lấy. Không suy diễn địa chỉ lịch sử nếu thiếu bằng chứng.

Khi cần khóa chức năng xác nhận, vẫn chạy phiên bản đọc được snapshot. Sau khi đã lưu lịch sử hoặc phiên bản của kiện, migration down từ chối xóa chúng. Giữ DB và chương trình đọc snapshot trong phương án rollback. Kiểm hai địa chỉ khác nhau của một Shop qua ít nhất một kiện cũ và một kiện mới trên bản restore cô lập trước cutover.
