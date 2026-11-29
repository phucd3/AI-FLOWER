# Pilot thương mại tách biệt

`APP_ENV=commercial_live` xác định chế độ ứng dụng. Phương án hiện tại dùng lại hạ tầng trong `thriving-freedom / staging` qua `COMMERCIAL_RAILWAY_REUSE_STAGING=true`, xác minh tên và UUID project, environment, Backend và job theo ngữ cảnh thực thi. Phương án environment riêng `commercial-live` vẫn dùng các giá trị mặc định và đường dẫn `/srv/ai-flower-commercial-media`. Cả hai dùng PostgreSQL 16 trong mạng riêng, database `ai_flower_commercial` và role runtime `flower_commercial_api` chỉ có quyền ứng dụng. Dữ liệu, số dư, media và tài khoản demo tiếp tục nằm trong database và thư mục cũ.

DBA cấp `flower_commercial_migrator` làm owner database và cài pgvector 0.8.7. Preflight chỉ đọc và yêu cầu PostgreSQL 16 cùng migrator không có thuộc tính quản trị toàn cụm. Dùng `COMMERCIAL_DATA_MODE=TEST` cho target kiểm thử và `LIVE` cho database trống đã được duyệt. Job và startup từ chối đổi nhãn trên database hiện có.

### Chuẩn bị staging trước khi bấm Deploy

1. **thriving-freedom → staging.** Trong **Deployments** của Backend, Frontend và job, lưu deployment ACTIVE hoặc Completed, SHA, Source, cấu hình hiệu lực trong Details và kiểm tra có tùy chọn Rollback cho hai service web. Mở deployment FAILED cũ để xác định pha lỗi từ dòng lỗi đầu tiên trong Build Logs, Pre-deploy hoặc Deploy Logs. Lưu các biến theo tên và giữ giá trị phục hồi trong nơi lưu bí mật được phép. Kiểm tra **Workspace → Usage**, dung lượng thực tế và mức tăng dự kiến trước khi khởi chạy job. Tái sử dụng volume dẫn tới một khoảng gián đoạn Backend khi redeploy.
2. **pgvector → Settings → Networking** xác minh private hostname `pgvector.railway.internal` và không có TCP Proxy. Quyền Railway và quyền PostgreSQL được kiểm tra riêng. DBA dùng phiên private đã được duyệt để chạy các lệnh chỉ đọc bên dưới. Kiểm tra bản backup đã mã hóa và bằng chứng restore của database staging, đồng thời xác định điểm phục hồi media. Kiểm tra khu vực lưu dữ liệu PostgreSQL, volume media và dung lượng/inode từ đúng container đã được cấp quyền. Dừng nếu còn thiếu backup/restore, không đủ dung lượng, hoặc phương thức xác thực mạng chưa được DBA duyệt.
3. **DBA tạo database mới sau gate.** Kiểm tra từ runner đã duyệt rằng kết nối mạng dùng mật khẩu sai cho role hợp lệ bị từ chối bằng lỗi xác thực. Rà soát toàn bộ HBA hiệu lực, thứ tự match, role membership và credential của service khác trong cluster. Nếu có `trust` bao phủ đường kết nối từ service trong mạng riêng hoặc ứng dụng còn giữ credential quản trị toàn cluster, dừng để DBA xử lý. Railway mã hóa kết nối giữa service bằng WireGuard; PostgreSQL vẫn phải xác thực role. Trên database quản trị, tạo hai role độc lập và database mới từ `template0` với `ALLOW_CONNECTIONS false`. Ngay trên database quản trị, thu hồi mọi quyền của `PUBLIC` **chỉ trên database mới**, cấp CONNECT cho hai role thương mại, rồi cho phép kết nối. Dùng phiên DBA đúng đích để cài `CREATE EXTENSION vector VERSION '0.8.7';`. Không thay quyền database cũ chỉ để làm preflight chạy qua.
4. **AI-FLOWER → Settings → Volumes** giữ mount `/srv/ai-flower-media`. Từ phiên SSH Backend đã được phép, xác minh mount và phiên bản Backend rollback trả 404 cho URL trong `/media/delivery_photos/`. Tạo thư mục mới trống `/srv/ai-flower-media/delivery_photos/commercial-live` trên cùng filesystem với quyền ghi cho UID ứng dụng, không sửa quyền, di chuyển hoặc xóa thư mục cũ. Dùng `MEDIA_ROOT=/srv/ai-flower-media/delivery_photos/commercial-live`. Giữ nguyên biến tự cấp `RAILWAY_VOLUME_MOUNT_PATH`. API thương mại chỉ phục vụ media trong cây mới. Đường dẫn lồng dưới `delivery_photos` giúp phiên bản staging bảo vệ cây thương mại khi rollback. Kiểm tra lại qua HTTP trên bản rollback đã xác minh, gồm cả URL lồng.
5. **flower-staging-migration → Settings** dùng Source cùng SHA với Backend, Root Directory `/backend`, Dockerfile, gỡ pre-deploy và healthcheck của job nếu có. Dùng `python -m app.railway_commercial preflight` làm Start Command trước. Khi job Completed với `Commercial migration preflight verified`, dùng `python -m app.railway_commercial bootstrap`. Sau khi schema đạt, cấp Admin đầu tiên bằng `python -m app.railway_commercial provision-first-admin`. Truyền `COMMERCIAL_MIGRATION_DATABASE_URL`, `COMMERCIAL_INITIAL_ADMIN_EMAIL` và `COMMERCIAL_INITIAL_ADMIN_PASSWORD` dưới dạng bí mật chỉ trong job khi cần. Gỡ các biến tạm và thu hồi credential job sau khi đã kiểm tra Admin. Lưu bằng chứng trạng thái job theo từng lệnh. Không seed fixture vào LIVE.

Trước khi chạy job hoặc đổi cấu hình Backend, gỡ tham chiếu `STAGING_MIGRATION_DATABASE_URL` khỏi deployment thương mại và giữ thông tin phục hồi trong nơi lưu bí mật được phép. Backend chỉ nhận DSN runtime thương mại. Kiểm tra `RECOVERY_MODE` có giá trị phù hợp với bước nghiệm thu đang thực hiện.

Các truy vấn chỉ đọc chạy trong phiên PostgreSQL staging đã được duyệt. Kết quả chứa metadata quản trị, giữ trong phiên Owner/DBA.

```sql
BEGIN READ ONLY;
SELECT current_database(), current_user, session_user, current_setting('server_version');
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;
SELECT installed_version, default_version FROM pg_available_extensions WHERE name = 'vector';
SELECT EXISTS (SELECT 1 FROM pg_available_extension_versions WHERE name = 'vector' AND version = '0.8.7') AS vector_087_available;
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls, rolreplication
FROM pg_roles WHERE rolname IN (current_user, 'flower_staging_api', 'flower_staging_migrator',
                              'flower_commercial_api', 'flower_commercial_migrator') ORDER BY rolname;
SHOW ssl;
ROLLBACK;
```

DBA kiểm tra thêm `pg_hba_file_rules` trong phiên có quyền phù hợp. Trên Backend Linux, lệnh chỉ đọc kiểm tra dung lượng media là `df -h /srv/ai-flower-media && df -i /srv/ai-flower-media && du -shx /srv/ai-flower-media`. Dùng đường dẫn từ `SHOW data_directory` để chạy `df -h` và `df -i` trong container `pgvector`. Khi cần rollback staging web, phục hồi đồng bộ cả hai deployment và Source/Settings đã lưu, xác minh staging DSN và mount gốc, rồi thử `/frontend-health`, `/ready`, catalog và quyền truy cập media. Giữ database thương mại và cây media mới để bảo toàn dữ liệu nếu đã phát sinh.

Giữ `COMMERCIAL_CHECKOUT_ENABLED=false`, `PAYOS_ENABLED=false` và `PAYOS_RECONCILIATION_ENABLED=false` trong smoke đầu. Chỉ bật checkout pilot với `COMMERCIAL_OWNER_PILOT_ONLY=true`, `COMMERCIAL_OWNER_CUSTOMER_IDS` chứa ID Customer do Owner kiểm soát, `COMMERCIAL_PILOT_CUSTOMER_IDS` thuộc tập Owner và các biến `COMMERCIAL_PILOT_TOTAL_VND`, `COMMERCIAL_PILOT_CUSTOMER_DAILY_VND`, `DELIVERY_CALENDAR_ENABLED=true` và VIETMAP. Trần tổng gồm cả đơn đã hủy hoặc hoàn. Trần theo khách tính theo ngày Việt Nam. Với payOS, xác minh ledger, routing quote, webhook có chữ ký và đối soát trước khi bật tạo link. Bắt buộc chọn `PAYOS_PILOT_CUSTOMER_IDS` thuộc danh sách checkout, `COMMERCIAL_PAYOS_MAX_ORDER_VND` và `PAYOS_FRONTEND_ORIGIN` khớp CORS. Sử dụng merchant dành cho pilot đã được Owner duyệt.

Frontend dùng cùng origin với API qua Caddy, `VITE_COMMERCIAL_LIVE=true`, `BACKEND_UPSTREAM` trỏ Backend private. Nhập cùng `COMMERCIAL_PROXY_SECRET` vào cả hai service qua Vault/Seal. Chỉ đặt `ACADEMIC_TRUSTED_PROXIES` bằng dải proxy đã xác minh của ingress. Backend dùng `CORS_FRONTEND_ORIGINS` chính xác, `JWT_EXPIRE_MINUTES=30`, cookie Secure/HttpOnly. Đăng ký email cần Resend, sender đã xác minh, `COMMERCIAL_TERMS_VERSION` và `COMMERCIAL_TERMS_URL` do Owner duyệt. Google Login cần client đã duyệt với callback `/api/v1/auth/social/google/callback`. Google public signup chỉ tạo Customer, bật dùng cờ riêng sau kiểm tra. Seller và Driver phải được Admin duyệt trước nghiệp vụ.

Hostname chính thức là `aiflower.id.vn`. Dùng **Frontend → Settings → Networking → Public Networking → Generate Domain** để kiểm tra trước qua hostname Railway cấp, Target Port `8080`. Backend và database chỉ dùng private networking. Xác minh chi phí tại **Workspace → Usage** trước khi cấp tài nguyên, giữ một replica mỗi service và trần 20 USD/tháng. Hard limit của workspace có thể làm gián đoạn mọi service trong workspace. Chỉ đặt hard limit trên workspace riêng của pilot. Không áp dụng hard limit lên workspace đồng dùng Academic.

Sau khi Owner duyệt nội dung, build Frontend với `VITE_COMMERCIAL_TERMS_APPROVED=true`, `VITE_COMMERCIAL_OPERATOR_NAME`, `VITE_COMMERCIAL_OPERATOR_ADDRESS` và `VITE_COMMERCIAL_SUPPORT_EMAIL` đã duyệt để công bố. Các biến `VITE_` ở đây là thông tin công khai. Backend dùng `COMMERCIAL_TERMS_VERSION=owner-pilot-2026-11-v1` và `COMMERCIAL_TERMS_URL=https://aiflower.id.vn/terms` ở đích chính thức. Đặt `COMMERCIAL_OWNER_SIGNUP_ROLES` dưới dạng JSON ánh xạ chính xác từng email do Owner kiểm soát sang `CUSTOMER`, `SELLER` hoặc `DRIVER` trước khi bật đăng ký. Google Signup chỉ dùng email được gán `CUSTOMER`. Checkout tiếp tục tắt đến khi các ID Customer được xác minh. Khi bật COD pilot, đặt `COMMERCIAL_PILOT_TOTAL_VND=1000000` và `COMMERCIAL_PILOT_CUSTOMER_DAILY_VND=500000`.

### Thông số và trình tự chuyển hostname chính

1. **AI-FLOWER → Settings** chỉ chuyển sau khi job đạt. Ghim commit thương mại đã review từ `phucd3/AI-FLOWER`; đổi Source có thể kích hoạt deploy. Cấu hình Root Directory `/backend`, Dockerfile, Pre-deploy `python -m app.railway_commercial check-schema` (120 giây), Start `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --no-access-log` và healthcheck `/ready` (300 giây). Backend và job dùng `APP_ENV=commercial_live`, `COMMERCIAL_RAILWAY_REUSE_STAGING=true`, `COMMERCIAL_DATA_MODE=LIVE`, `FLOWER_COMMERCIAL_PROJECT_ID` và `FLOWER_COMMERCIAL_ENVIRONMENT_ID` là UUID đã xác minh, `MEDIA_ROOT` như trên và `DATABASE_URL` riêng cho role `flower_commercial_api` tại `pgvector.railway.internal:5432/ai_flower_commercial`. Backend thêm `FLOWER_COMMERCIAL_BACKEND_SERVICE_ID`, job thêm `FLOWER_COMMERCIAL_MIGRATION_SERVICE_ID`, nhập UUID của service tương ứng. Không tự khai báo các biến hệ thống `RAILWAY_*_ID`. Cấp secret JWT, delivery OTP và ingress riêng cho thương mại. Giữ `PUBLIC_REGISTRATION_ENABLED=false`, `SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED=false`, `SOCIAL_GOOGLE_ENABLED=false`, `COMMERCIAL_CHECKOUT_ENABLED=false`, `PAYOS_ENABLED=false`, `PAYOS_RECONCILIATION_ENABLED=false` và các cờ Gemini tắt khi deploy lần đầu. Khi Backend ACTIVE và readiness đạt, **ai-flower-frontend → Settings** dùng cùng SHA, Root Directory `/frontend`, Dockerfile và entrypoint mặc định, `PORT=8080`, healthcheck `/frontend-health`, `BACKEND_UPSTREAM=http://ai-flower.railway.internal:8000`, `VITE_COMMERCIAL_LIVE=true`, `VITE_ACADEMIC_DEMO=false`. Dùng hostname Railway đã có nếu khả dụng. Giữ Backend và pgvector private.
2. **Hostname tạm.** Đặt `CORS_FRONTEND_ORIGINS` thành đúng HTTPS origin Railway cấp, gồm hostname và không có dấu `/` cuối. Kiểm `/frontend-health`, `/ready`, kết nối private và xác thực Admin. Mở `/terms` trong cửa sổ ẩn danh, kiểm tiêu đề, bản điều khoản đã duyệt, thông tin liên hệ và nội dung lưu giữ. Xác minh DOM đã render và đường dẫn cuối là `/terms`, không có nhãn dự thảo hay thông tin chờ xác nhận. Giữ đăng ký tắt nếu bất kỳ mục nào thiếu. Nếu cần thử OAuth thật ở hostname tạm, dùng OAuth client riêng cho pilot với callback hostname tạm và `SOCIAL_GOOGLE_REDIRECT_ORIGIN` tương ứng. Sau cutover thử lại trên hostname chính. Cookie `__Host-` dùng riêng theo hostname nên người dùng đăng nhập lại khi đổi host.
3. **Điểm phục hồi trước cutover.** Xác minh deployment ACTIVE của hai frontend, lưu cấu hình custom domain gốc, các DNS có hiệu lực ở P.A Việt Nam gồm loại, tên, giá trị, TTL và TXT xác minh theo Railway. Giữ deployment và database Academic làm dự phòng, xác minh readiness qua hostname Railway của Academic. Giữ checkout thương mại tắt trong cửa sổ chuyển domain. Nếu không thể gắn domain trên dịch vụ đích khi domain đang thuộc Academic, chỉ tháo liên kết cũ sau khi sẵn sàng gắn lại ngay trong cùng cửa sổ có rollback.
4. **Frontend thương mại → Settings → Networking → Public Networking → Custom Domain.** Nhập `aiflower.id.vn`, Target Port `8080`. Tại P.A Việt Nam dùng record apex `@` theo giá trị Railway cung cấp. Apex cần ALIAS động hoặc CNAME flattening. Thêm TXT đúng tên và giá trị Railway hiển thị. Dừng nếu P.A không hỗ trợ record apex phù hợp. Giữ nguyên NS, MX, SPF/DKIM và các bản ghi khác. Không thay apex bằng một IP Railway tự suy đoán. Trong cửa sổ kiểm tra có thể cho phép cả hai origin bằng `CORS_FRONTEND_ORIGINS=https://aiflower.id.vn,https://<railway-host>`. Sau nghiệm thu đặt `CORS_FRONTEND_ORIGINS=https://aiflower.id.vn` và ngừng dùng hostname tạm cho phiên khách.
5. **Giá trị provider tại đích chính.** Đặt `COMMERCIAL_TERMS_URL=https://aiflower.id.vn/terms`, `SOCIAL_GOOGLE_REDIRECT_ORIGIN=https://aiflower.id.vn`, `PAYOS_FRONTEND_ORIGIN=https://aiflower.id.vn`. Google Auth Platform → Clients → client thương mại → Authorized redirect URIs thêm `https://aiflower.id.vn/api/v1/auth/social/google/callback`. Kiểm lại điều khoản đã công bố ở apex bằng trình duyệt, `Secure`/`HttpOnly`, HSTS, same-origin, OTP thật và Google Login trước khi bật đăng ký. Sau đó xác minh Gemini và VIETMAP, rồi bật COD cho ID Customer đã duyệt. Sau khi COD đạt và Owner duyệt kênh payOS, đặt webhook `https://aiflower.id.vn/api/v1/payments/payos/webhook` trên đúng kênh merchant thương mại, khi `PAYOS_RECONCILIATION_ENABLED=true` và `PAYOS_ENABLED=false`. Sau khi webhook được chấp nhận, chỉ bật tạo link và giao dịch khi Owner xác nhận số tiền và tài khoản nhận. Bí mật provider nhập và Seal trong Railway.
6. **Rollback.** Nếu HTTPS, readiness hoặc auth lỗi trước khi mở nhận đơn, tắt đăng ký và checkout ở commercial, gắn lại apex về Frontend Academic, phục hồi record DNS/TXT/TTL đã lưu và kiểm `/ready`, catalog và Google Login Academic. Nếu đã phát sinh đơn thương mại, khóa checkout và tắt tạo link mới trước, giữ DB và sổ cái commercial cùng endpoint đối soát cho giao dịch mở, đối chiếu trạng thái và chọn cửa sổ rollback trước khi đổi apex. Không hướng webhook commercial sang backend Academic.

**Backend → Variables**, nhập theo từng gate. Resend dùng `EMAIL_PROVIDER=resend`, `EMAIL_FROM` là sender đã xác minh, `RESEND_API_KEY` Seal, `DEMO_OTP_SINK_ENABLED=false`. Google dùng `SOCIAL_GOOGLE_CLIENT_ID`, `SOCIAL_GOOGLE_CLIENT_SECRET` Seal và hai cờ login/signup riêng. VIETMAP dùng `ROAD_DISTANCE_PROVIDER=vietmap`, `VIETMAP_API_BASE_URL=https://maps.vietmap.vn`, `VIETMAP_API_KEY` Seal và `DELIVERY_CALENDAR_ENABLED=true`. Gemini dùng `AI_EMBEDDING_PROVIDER=gemini`, `AI_EMBEDDING_MODEL=gemini-embedding-2`, `AI_EMBEDDING_VERSION=gemini-retrieval-commercial-v1`, `AI_EMBEDDING_DIMENSIONS=1536` và `AI_EMBEDDING_API_KEY` Seal. Sau khi lập chỉ mục catalog thật và đo cutoff riêng, đặt `AI_EMBEDDING_MIN_COSINE` trước khi bật semantic rồi hybrid. `AI_GEMINI_API_KEY` tách riêng cho LLM, Vision và Seller Copilot, bật từng cờ sau kiểm tra quota và quyền sử dụng. Với payOS, Seal `PAYOS_CLIENT_ID`, `PAYOS_API_KEY` và `PAYOS_CHECKSUM_KEY` của kênh đã duyệt. Không đăng ký webhook vào kênh đang phục vụ môi trường khác.

### Kiểm lưu giữ trước khi công bố

Đặt `LOCATION_RETENTION_DAYS=30`, `LOCATION_RETENTION_CLEANUP_INTERVAL_SECONDS=86400`. Worker vận hành xóa mẫu vị trí quá hạn của tài xế không còn chuyến hoạt động. Trong môi trường cho phép đăng ký, cùng worker xóa hồ sơ chưa xác minh sau khi hết hạn 24 giờ và xóa bản ghi OTP đăng ký khi OTP hết hạn quá 24 giờ. Đối chiếu lịch worker và log `Driver location retention pass failed` sau deploy, dùng số liệu tổng hợp khi kiểm dữ liệu đến hạn. Thời hạn đơn hàng, hồ sơ thanh toán, ảnh chứng từ và quy trình hạn chế/xóa khi có yêu cầu cần Owner duyệt cùng người phụ trách và cơ chế thực thi trước khi công bố. Bản ứng viên không tự xóa các hồ sơ đó.

Owner mở `/register` với ba địa chỉ đã duyệt, xác thực OTP rồi đăng nhập Admin → Duyệt hồ sơ để duyệt Seller và Driver. Dùng phiên riêng cho từng vai trò. Trong kênh người bán, nhập thông tin shop, địa chỉ và giờ hoạt động, cấu hình vùng và khung giờ giao. Tại Sản phẩm, đăng hoa, ảnh và giá. Tại Tồn kho, nhập biến thể và lô hàng đang có. Customer lưu địa chỉ thật. Admin xác minh điểm lấy và địa chỉ giao trước báo giá. Đối chiếu ID Customer trong tài khoản Admin trước khi bật checkout COD. Sau chuyến đầu, Admin kiểm chứng từ, duyệt COD và xuất CSV theo ngày Việt Nam từ MIS thương mại.

### Điều kiện trước vận hành chính thức: quản lý hồ sơ khi đóng đăng ký

Bản trước `cc3d8a2946fed1e557cdb79a33c5f4fd761476be` ẩn tab **Duyệt hồ sơ** và trả HTTP 404 cho cả danh sách, chi tiết và quyết định khi tắt `PUBLIC_REGISTRATION_ENABLED`. Bản sửa đã triển khai cả Backend và Frontend. Trong bản thương mại, cờ này khóa đăng ký email, xác thực OTP đăng ký và gửi lại OTP. Admin vẫn quản lý được hồ sơ đã tồn tại. Seller và Driver đang chờ duyệt vẫn đăng nhập để theo dõi hồ sơ, trong khi các API nghiệp vụ tiếp tục yêu cầu tài khoản đã duyệt. Google Signup vẫn có cờ riêng. Lịch sử, quyền Admin và kiểm tra `expected_status` tiếp tục được áp dụng. Hành vi tắt đăng ký đã PASS trên TEST.

Triển khai riêng Backend rồi Frontend theo SHA của ứng viên. Pre-deploy giữ `python -m app.railway_commercial check-schema`. Bootstrap thương mại đã tạo bảng onboarding và catalog nên bản sửa dùng schema hiện có. Điểm phục hồi trước thay đổi ngày 29/11/2026 là Backend `deb1c593-32cb-45c8-8029-7810f4bf45ad` và Frontend `0a982fcc-b7a9-4af0-ad41-61e388efa4b4`. Kiểm tra `/ready` sau Backend, `/frontend-health` sau Frontend, rồi kiểm tra Admin và hai Dashboard bằng phiên Owner. Khi cần phục hồi cả hai service, đưa Frontend về deployment cũ trước Backend. Áp dụng thay đổi theo từng service để giữ patch môi trường đang staged.

Ngày 29/11/2026, Owner xác nhận bản sửa đang ACTIVE với Backend `70109bc1-5ed6-4cac-b4ab-b2cf57326c9a` và Frontend `fc8ba2b6-d306-4f17-ae5c-f52b23f463fa`. Kiểm tra độc lập trên hostname pilot cho thấy `/ready` và `/frontend-health` trả 200, bundle chứa màn danh mục mới, API danh mục Admin và API Seller/Driver trả 401 ở phiên khách. Catalog công khai có 0 sản phẩm khi kiểm tra. Nghiệm thu tạo danh mục và Dashboard bằng phiên Owner đang chờ.

### Nhập catalog và tồn kho của Owner Pilot

1. **Admin → Danh mục sản phẩm:** kiểm tra danh sách, thêm tên danh mục thật và mô tả nếu cần. Admin thương mại có quyền tạo và sửa, Seller có quyền đọc và chọn khi chỉnh sản phẩm. Sửa tên giữ nguyên ID và quan hệ với sản phẩm.
2. **Người bán → Cửa hàng:** kiểm tra địa chỉ lấy hàng, giờ hoạt động và khung giờ giao. Tại **Sản phẩm → Thêm sản phẩm**, nhập tên, loại hoa, mô tả, danh mục, giá cơ bản và ảnh có quyền sử dụng. Ảnh chính dùng JPG, PNG hoặc WEBP, tối đa 5 MB.
3. **Giá và tồn kho:** nhập tên, SKU nếu có, giá và loại hàng cho từng biến thể. Nếu quản lý theo lô, nhập `0` vào tồn không theo lô, lưu rồi mở **Tồn kho → Nhập lô mới**. Nhập đúng mã lô, hạn dùng và số lượng thật. Hệ thống dùng tổng còn lại của các lô hợp lệ khi biến thể có lô hàng.
4. Mở lại danh sách Seller và trang sản phẩm ở phiên Customer để đối chiếu giá, ảnh, danh mục và tồn. Ghi lại ID sản phẩm và biến thể để kiểm tra VIETMAP, AI, COD và MIS sau đó.

### Chuẩn bị hai điểm giao nhận cho đơn COD đầu tiên

Giữ `COMMERCIAL_CHECKOUT_ENABLED=false` trong lúc kiểm tra báo giá. Seller ghim và lưu điểm lấy trong **Cửa hàng**. Customer ghim và lưu điểm giao trong **Cài đặt → Sổ địa chỉ** hoặc tại checkout. Admin vào **Vận đơn & Tuyến giao → Xác minh điểm giao nhận**, tải từng điểm theo ID, đối chiếu địa chỉ và tọa độ, nhập mã phiếu xác minh và xác nhận. Đổi địa chỉ hoặc ghim sẽ yêu cầu xác minh lại. Dùng các thao tác API bên dưới cho deployment cũ `cc3d8a2` khi màn hình chưa có bộ chọn vị trí.

Các thao tác dưới đây chỉ dùng origin thương mại Railway đã xác minh. Mở Developer Tools → Console trong tab đang đăng nhập đúng vai trò nếu chưa có giao diện cho thao tác. Cookie phiên được gửi cùng origin. Không chép cookie, OTP hoặc nội dung địa chỉ vào chat. Dùng dữ liệu thật và mã tham chiếu kiểm tra nội bộ.

Trong phiên **Customer**, mở trang Cài đặt và chạy:

~~~js
await (async () => {
  if (location.origin !== 'https://ai-flower-frontend-staging.up.railway.app') throw new Error('Sai hostname pilot')
  const base = '/api/v1'
  const read = async (path) => {
    const res = await fetch(base + path, { cache: 'no-store' })
    if (!res.ok) throw new Error(path + ' HTTP ' + res.status)
    return res.json()
  }
  if ((await read('/auth/me')).role !== 'CUSTOMER') throw new Error('Cần phiên Customer')
  const addresses = await read('/customer/addresses')
  if (!addresses.length) throw new Error('Tạo địa chỉ giao hàng thật trước')
  console.table(addresses.map(({ id, address, district, city }) => ({ id, address, district, city })))
  const requestedId = prompt('ID địa chỉ giao cần ghim')
  if (requestedId === null) return
  const row = addresses.find(item => item.id === Number(requestedId))
  if (!row) throw new Error('ID địa chỉ không thuộc phiên này')
  const lat = prompt('Vĩ độ thật của điểm giao theo độ thập phân')
  const lng = prompt('Kinh độ thật của điểm giao theo độ thập phân')
  if (!lat?.trim() || !lng?.trim()) return
  const latitude = Number(lat)
  const longitude = Number(lng)
  if (!Number.isFinite(latitude) || Math.abs(latitude) > 90 ||
      !Number.isFinite(longitude) || Math.abs(longitude) > 180) throw new Error('Tọa độ không hợp lệ')
  if (!confirm('Lưu tọa độ đã kiểm tra cho địa chỉ #' + row.id + '?')) return
  const { recipient_name, recipient_phone, city, district, address, note, is_default } = row
  const res = await fetch(base + '/customer/addresses/' + row.id, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recipient_name, recipient_phone, city, district, address, note, is_default, latitude, longitude }),
  })
  if (!res.ok) throw new Error('Lưu tọa độ HTTP ' + res.status)
  const saved = await res.json()
  console.info('Đã lưu ghim cho địa chỉ #' + saved.id + '. Chuyển ID này cho Admin để xác minh.')
})()
~~~

Trong phiên **Admin**, chạy riêng cho `shop` và `customer-address`. Dùng ID shop từ sản phẩm đã đăng và ID địa chỉ của phiên Customer. Chỉ xác nhận sau khi đã đối chiếu điểm ghim thực tế. Mã tham chiếu là mã phiếu nội bộ đã dùng để xác minh, dài từ 5 ký tự.

~~~js
await (async () => {
  if (location.origin !== 'https://ai-flower-frontend-staging.up.railway.app') throw new Error('Sai hostname pilot')
  const base = '/api/v1'
  const me = await fetch(base + '/auth/me', { cache: 'no-store' })
  if (!me.ok || (await me.json()).role !== 'ADMIN') throw new Error('Cần phiên Admin')
  const kind = prompt('Nhập shop hoặc customer-address')
  if (kind === null) return
  if (!['shop', 'customer-address'].includes(kind)) throw new Error('Sai loại điểm')
  const id = Number(prompt('ID điểm cần xác minh'))
  if (!Number.isSafeInteger(id) || id < 1) throw new Error('ID không hợp lệ')
  const path = base + '/admin/routing-locations/' + kind + '/' + id
  const review = await fetch(path, { cache: 'no-store' })
  if (!review.ok) throw new Error('Đọc điểm HTTP ' + review.status)
  const point = await review.json()
  if (!point.fingerprint) throw new Error('Điểm chưa có đủ địa chỉ và tọa độ')
  if (point.verified) { console.info('Điểm đã xác minh', kind, id); return }
  const message = [point.address, point.district, point.city].filter(Boolean).join(', ') +
    '\n' + point.latitude + ', ' + point.longitude + '\nXác nhận đã đối chiếu với điểm thật?'
  if (!confirm(message)) return
  const evidence = prompt('Mã phiếu xác minh nội bộ')
  if (evidence === null) return
  const evidence_reference = evidence.trim()
  if (evidence_reference.length < 5 || evidence_reference.length > 255) throw new Error('Mã tham chiếu không hợp lệ')
  const result = await fetch(path, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ fingerprint: point.fingerprint, evidence_reference }),
  })
  if (!result.ok || !(await result.json()).verified) throw new Error('Xác minh thất bại HTTP ' + result.status)
  console.info('Điểm đã xác minh', kind, id)
})()
~~~

Sau khi bật cấu hình VIETMAP và lịch giao, Customer thêm biến thể còn hàng vào giỏ, chọn địa chỉ đã xác minh, ngày và giờ Việt Nam còn chỗ. Đọc báo giá trước khi mở checkout. Chỉ đạt khi `eligible=true`, nguồn `ROAD`, khoảng cách, ETA và phí có giá trị. `PICKUP_UNVERIFIED` chỉ về điểm shop. `DESTINATION_UNVERIFIED` chỉ về địa chỉ giao. Chỉ mở checkout giới hạn Customer Pilot đã xác minh với trần **1.000.000 ₫ toàn pilot** và **500.000 ₫ mỗi Customer mỗi ngày** sau khi báo giá đạt. Giữ payOS tắt trong ca COD.

### Nghiệm thu provider trên hostname pilot

- **Tìm và ghim địa chỉ:** Trong sổ địa chỉ, checkout và hồ sơ shop, người dùng có thể tìm địa chỉ, ghim trên bản đồ hoặc chọn dùng vị trí hiện tại. Bật tìm kiếm bằng `VIETMAP_ADDRESS_API_KEY` (Seal, quyền Autocomplete v4 và Place v4) trên Backend thương mại. `VIETMAP_ADDRESS_DAILY_LIMIT=150` là mức mặc định cho tổng hai API, tính theo ngày UTC. Ghim thủ công và GPS vẫn dùng được khi tìm kiếm bị giới hạn hoặc chưa cấu hình. Tọa độ mới cần xác minh trước khi báo giá. Customer dùng nút lưu điểm ngay tại checkout hoặc sổ địa chỉ. Admin xác minh hai điểm bằng quy trình hiện có.

- **Google Login:** Trong Google Auth Platform → Clients, dùng OAuth client thương mại với Authorized redirect URI `https://ai-flower-frontend-staging.up.railway.app/api/v1/auth/social/google/callback`. Trên Backend, đặt `SOCIAL_GOOGLE_REDIRECT_ORIGIN=https://ai-flower-frontend-staging.up.railway.app`, `SOCIAL_GOOGLE_CLIENT_ID`, `SOCIAL_GOOGLE_CLIENT_SECRET` (Seal), `SOCIAL_GOOGLE_ENABLED=true`. Giữ `SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED=false` và `SOCIAL_GOOGLE_SIGNUP_ENABLED=false` trong ca đầu. Khi `/api/v1/auth/social/providers` trả `google`, dùng Customer hiện có vào **Cài đặt → Đăng nhập liên kết → Liên kết Google**, sau đó đăng xuất và đăng nhập Google để đối chiếu cùng ID Customer.
- **Google khi chuyển tên miền:** Giữ nguyên OAuth client và thêm Authorized redirect URI thứ hai `https://aiflower.id.vn/api/v1/auth/social/google/callback`. Liên kết Google lưu `client_id`, đổi sang client khác sẽ khiến liên kết cũ không đăng nhập được. Backend chỉ phục vụ OAuth trên một `SOCIAL_GOOGLE_REDIRECT_ORIGIN` tại một thời điểm. Chuyển giá trị này sang `https://aiflower.id.vn` cùng cấu hình CORS sau khi DNS và HTTPS đạt, rồi đăng nhập lại và so sánh ID Customer. Khi rollback, trả `SOCIAL_GOOGLE_REDIRECT_ORIGIN` về hostname pilot, giữ nguyên client và hai callback đã đăng ký.
- **VIETMAP:** Trên Backend, cấu hình `ROAD_DISTANCE_PROVIDER=vietmap`, `VIETMAP_API_BASE_URL=https://maps.vietmap.vn`, `VIETMAP_API_KEY` (Seal) và `DELIVERY_CALENDAR_ENABLED=true`. Key phải có quyền Route v4 xe máy. Đối chiếu báo giá với hai điểm đã xác minh ở trên trước khi bật checkout.
- **Gemini:** Bắt đầu Embedding bằng `AI_GEMINI_EMBEDDING_ENABLED=true`, `AI_EMBEDDING_PROVIDER=gemini`, `AI_EMBEDDING_MODEL=gemini-embedding-2`, `AI_EMBEDDING_VERSION=gemini-retrieval-commercial-v1`, `AI_EMBEDDING_DIMENSIONS=1536` và `AI_EMBEDDING_API_KEY` (Seal). Khi đã có catalog thật với thuộc tính hoa, màu, dịp, dùng phiên Admin gọi `POST /api/v1/admin/ai/product-embeddings/reindex?limit=1&offset=0` cho batch đầu. Kiểm tra kết quả model, namespace, số lượt lập chỉ mục hoặc giữ nguyên và `remaining_after_batch`. Hiệu chỉnh `AI_EMBEDDING_MIN_COSINE` trên catalog thương mại trước khi bật semantic. Dùng `AI_GEMINI_API_KEY` (Seal) cho các ca riêng LLM, Seller Copilot và Vision. Có thể kiểm tra LLM bằng lời chúc hợp lệ trước. Tư vấn Gemini từ catalog cần ít nhất hai lựa chọn thực sự đủ điều kiện đặt. Vision cần ID Customer Owner và SHA-256 ảnh được duyệt.
- **Admin Logistics Copilot:** Bản bổ sung để `AI_GEMINI_ADMIN_LOGISTICS_COPILOT_ENABLED=false` mặc định. Khi có ít nhất hai cảnh báo, có thể bật riêng để Gemini ưu tiên thứ tự trên các cảnh báo có sẵn. Dữ liệu gửi chỉ gồm số tổng hợp và loại cảnh báo cố định. Quy tắc vẫn tạo tất cả cảnh báo. Gemini dùng chung ngân sách generation theo tiến trình, tối đa một tác vụ đồng thời. Mặc định 3 request/phút, 24 request/ngày và 12.000 token đầu vào/phút. Timeout text 4 giây, Vision 5 giây. Budget cục bộ bắt đầu lại sau restart, vì vậy quota Google AI Studio mới là giới hạn xuyên restart. Khóa tính năng khi chưa duyệt quota provider. Lỗi provider giữ thứ tự theo quy tắc và không điều phối chuyến tự động.

Áp dụng từng cấu hình thương mại như một thay đổi có phạm vi riêng trên Backend, giữ patch môi trường đang staged. Sau khi COD thật hoàn tất, đối chiếu theo ID đơn và chuyến giao, số tiền ứng, số tiền thu và chứng từ. Xuất CSV tại **Admin → MIS thương mại** theo ngày Việt Nam và kiểm tra nguồn `LIVE OWNER PILOT`. Gate payOS thực hiện sau COD theo thông số merchant Owner đã duyệt.

Ví Customer chỉ thanh toán và nhận khoản hoàn đủ điều kiện. Seller yêu cầu rút từ doanh thu khả dụng vào tài khoản thụ hưởng đã xác minh. Quy trình ghi nhận đã chuyển khoản cần hai Admin đủ quyền khác nhau. Sau khi chuyển khoản thực tế, Admin thứ hai đối chiếu số tiền, bốn số cuối tài khoản nhận và mã chứng từ để ghi trạng thái `PAID`.

### Checkpoint thương mại trước cutover

- Lưu SHA và deployment ACTIVE Backend/Frontend đang phục vụ cùng rollback khả dụng. Với bản `cc3d8a2`, điểm xuất phát là Backend `70109bc1-5ed6-4cac-b4ab-b2cf57326c9a`, Frontend `fc8ba2b6-d306-4f17-ae5c-f52b23f463fa` do Owner xác nhận. Xác minh lại trước cửa sổ chuyển.
- Khi đã có dữ liệu kinh doanh, chuẩn bị bản phục hồi riêng database `ai_flower_commercial` và media thương mại thuộc cùng cửa sổ nhất quán. Đối chiếu ít nhất đơn, sổ giao dịch, ảnh chứng từ và trạng thái webhook. Ghi chủ thể duyệt và thời điểm. Bản sao staging cũ không thay cho checkpoint thương mại hiện tại.
- Pilot cutover thanh toán dùng một shop. Chốt merchant và số tiền duyệt, thêm webhook cho `https://aiflower.id.vn/api/v1/payments/payos/webhook` sau khi hostname đó phục vụ Backend thương mại. Xác minh chữ ký với checksum key của đúng kênh merchant. Đối chiếu số tiền nguyên VND, mã đơn, link và biên nhận duy nhất. Sai số tiền hoặc giao dịch trùng đưa vào đối soát theo trạng thái hiện có. Giữ xử lý webhook cho giao dịch mở khi tắt tạo link mới.

Khi cần ngừng nhận đơn, tắt `PAYOS_ENABLED` và `COMMERCIAL_CHECKOUT_ENABLED`. Giữ `PAYOS_RECONCILIATION_ENABLED` nếu còn link hoặc giao dịch cần đối soát. Giữ nguyên database và ledger. Thử provider trong môi trường cô lập trước khi chuyển traffic.

**Cửa sổ sao lưu thương mại.** Chốt thời điểm với Seller sau khi họ lưu xong catalog. Đối soát hết link payOS, tiền COD và giao dịch đang xử lý trước khi tạm dừng ghi. Với quyền vận hành hiện có, mở đúng `thriving-freedom → staging → AI-FLOWER`, lưu deployment ID và trạng thái các biến đang hoạt động. Sau khi có cửa sổ được duyệt, cô lập request ghi và dừng worker bằng `RECOVERY_MODE=true` theo phạm vi Backend. Trong chế độ này `/ready` trả 503 theo thiết kế và webhook cũng dừng, nên phải giữ luồng đối soát bên ngoài sẵn sàng cho đến khi không còn giao dịch mở. DBA xác nhận phiên ứng dụng cũ đã drain, job migration không hoạt động, và không còn tác vụ hoặc Console có thể ghi. Dùng kiểm soát từ hạ tầng để duy trì trạng thái đó đến hết capture, kể cả khi ứng dụng khởi động lại.

Từ phiên private được cấp quyền, khẳng định `current_database()='ai_flower_commercial'`, PostgreSQL 16 và pgvector 0.8.7. Mở một transaction `REPEATABLE READ READ ONLY` giữ `pg_export_snapshot()` đến khi cả `pg_dump -Fc --create --snapshot=…` và truy vấn đối chiếu chạy xong. Ghi số dòng và SHA-256 từng bảng từ snapshot đó, cùng schema, constraints, indexes, owner và ACL. So sánh trạng thái sequence trước và sau vì sequence không theo snapshot MVCC. Ghi nhận tên role và grant cần phục hồi qua truy vấn catalog, tránh thu thập hash mật khẩu. Mã hóa trực tiếp dump và manifest bằng CMS AES-256-GCM với chứng thư đã ghim cho lần capture thương mại.

Trong cùng cửa sổ, từ Console Backend chỉ tar `/srv/ai-flower-media/delivery_photos/commercial-live` trên volume hiện có. Kiểm tra đường dẫn không có symlink, ghi SHA-256 của từng file theo đường dẫn tương đối trước và sau, đối chiếu cùng mốc cửa sổ với database. Mã hóa tar và manifest ở nguồn, rồi tải ciphertext cùng SHA-256 bằng kênh Console → Files nếu scope thương mại đã được duyệt. Xác minh SHA-256 ở đích trước khi thoát cửa sổ, lưu bằng chứng rollback cấu hình, khôi phục phục vụ và kiểm tra `/ready`, `/frontend-health` và catalog. Việc xác minh Docker restore thực hiện offline sau khi dịch vụ đã phục hồi, với image PostgreSQL 16 + pgvector tương ứng, không map cổng, không dùng mạng provider và không mount media LIVE. So sánh bảng, hash, sequence, schema, ACL, ledger, tồn kho và liên kết media theo manifest. Kiểm tra embedding namespace thương mại và số chiều nếu đã bật. Cutover cần restore thương mại đạt với bằng chứng đầy đủ.

MIS thương mại chỉ dành cho Admin, gắn nhãn từ provenance đã kiểm tra lúc startup. Nguồn từng đơn được ghi cùng transaction checkout và chỉ cấp INSERT/SELECT cho runtime. Dashboard và CSV tách số đơn, giá trị đặt hàng và tiền thu theo TEST, LIVE OWNER PILOT, LIVE CUSTOMER. Đơn LIVE lịch sử thiếu nguồn được tách thành chưa rõ nguồn. Khoảng ngày theo giờ Việt Nam, ngày kết thúc không bao gồm. Giá trị đơn là giá trị đặt hàng trước hoàn, gồm cả đơn hủy trong khoảng. Tiền thu COD/payOS là tổng trước hoàn theo `paid_at`. Tiền hoàn qua ví là chỉ số riêng. Khoản thu sau hoàn ngoài ví chỉ hiện khi sổ đối soát ngoài ví được cấu hình. Tồn kho là snapshot lô còn hạn tại thời điểm xem. Chỉ số tư vấn là tương quan đơn thanh toán trong 7 ngày, không chứng minh tác động nhân quả.

Giữ cờ AI tắt để dùng tìm kiếm cục bộ. Gemini Embedding chỉ dùng namespace `gemini-retrieval-commercial-v1`, với thuộc tính hoa, màu và dịp đã chuẩn hóa. Hiệu chỉnh cutoff riêng trên catalog thương mại trước khi bật semantic rồi hybrid. LLM chỉ chọn phương án đã được máy chủ kiểm chứng hoặc viết lời chúc theo enum. Giới hạn hiện tại áp dụng theo tiến trình, vì vậy pilot dùng một replica và quota phía provider. Bật Vision riêng sau khi Owner xác nhận quota và duyệt SHA-256 của ảnh hoa không chứa dữ liệu cá nhân qua `COMMERCIAL_VISION_IMAGE_SHA256`. API chỉ gửi ảnh đã được xử lý lại, từ Customer thuộc danh sách Owner. Seller Copilot bật riêng, chỉ gửi loại hoa và màu đã chuẩn hóa.



### Xác minh tự động địa chỉ giao nhận

Bản phát hành thêm bằng chứng địa chỉ VIETMAP Place/Reverse do Backend ký cần thay đổi schema cộng thêm `20261129_provider_location_verification`. Chạy qua migration job thương mại hiện có bằng migrator role; không dùng API runtime role và không chạy trên Academic. Với database thương mại đã bootstrap, action `bootstrap` có thể chạy lại an toàn và chỉ áp dụng thay đổi này, đồng thời giữ nguyên các phê duyệt Admin hiện có. Sau đó chạy `check-schema` bằng runtime role và xác nhận `/ready` trước khi deploy Backend. Migration down cố ý từ chối xóa dữ liệu audit do provider xác minh; nếu cần rollback khi đã có các dòng này, rollback code và giữ schema cộng thêm.

Bằng chứng do Backend ký, gắn với user đã xác thực, role, địa chỉ đã chuẩn hóa và tọa độ, hết hạn sau 10 phút. Chỉ phản hồi server từ VIETMAP Place v4 hoặc kết quả Reverse v4 cách ghim tối đa 50 m mới cấp được bằng chứng. Người dùng phải xác nhận địa chỉ và ghim trước khi lưu. PostgreSQL ghi nhận token dùng một lần trong cùng transaction với địa chỉ, kể cả khi gửi đồng thời. Đo độ chính xác điểm giao thực tế trong Owner Pilot trước khi mở rộng. Kết quả độ tin cậy thấp vẫn nằm trong hàng đợi Admin rà soát tuyến. Giữ nguyên kiểm tra Admin, báo giá cuối cùng và Owner Pilot; token này không cho phép tạo đơn và không bỏ qua giới hạn checkout.

Bản đồ Leaflet dùng HTTPS OpenStreetMap tile mặc định, có ghi công và liên kết báo lỗi. OSM tile có best-effort, không SLA; nếu cần cam kết vận hành lớn hơn, cấu hình nguồn thương mại HTTPS và ghi công chính xác bằng `VITE_COMMERCIAL_MAP_TILE_URL` cùng `VITE_COMMERCIAL_MAP_ATTRIBUTION`. Không đặt secret server-side trong biến `VITE_`.

### Mở đăng ký email công khai độc lập với giao dịch Owner Pilot (ứng viên, chưa nghiệm thu)

- Cờ mới `COMMERCIAL_PUBLIC_EMAIL_SIGNUP_ENABLED` mặc định false. Chỉ áp dụng cho đăng ký email thương mại khi `PUBLIC_REGISTRATION_ENABLED=true`; không mở Google Signup, checkout, COD hay payOS. Giữ `COMMERCIAL_OWNER_PILOT_ONLY=true`, các ID Owner/pilot, trần giao dịch và danh sách Google hiện tại. Không xóa mapping Owner.
- Owner duyệt riêng nội dung điều khoản mới và thông báo xử lý dữ liệu địa chỉ/bản đồ. Tạm đóng đăng ký email trong cửa sổ chuyển phiên bản; giữ quản lý hồ sơ và tài khoản đã xác thực. Sau khi duyệt, build Frontend với `VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS=true`, `VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED=true` và các biến công bố hiện hành. Xác minh /terms hiển thị bản `public-registration-2026-11-v1`, không có nhãn dự thảo. Backend đặt `COMMERCIAL_TERMS_VERSION=public-registration-2026-11-v1`, URL đúng hostname pilot. Chỉ sau đó bật hai cờ đăng ký email. Hồ sơ OTP chưa xác thực thuộc điều khoản cũ phải bắt đầu lại đăng ký; không xóa tài khoản đã xác thực.
- Trước mở: kiểm Resend quota thực tế (bao gồm email khôi phục), ngân sách OTP toàn hệ thống theo ngày, rate limit IP/email trên PostgreSQL, chống spam, cảnh báo 429/5xx, quyền vai trò và phiên. Nếu quota không rõ hoặc điều khoản chưa duyệt thì không mở. Kiểm thử Customer/Seller/Driver email ngoài mapping, xác thực OTP một lần, trùng email, OTP sai/hết hạn, Seller/Driver PENDING và Admin duyệt, chặn ADMIN signup, checkout/payOS của tài khoản ngoài pilot bị từ chối; kiểm thử cả Google và Academic không đổi. Không dùng hộp thư người khác hay giao dịch giả trên LIVE.
- Rollout theo từng service đúng SHA; giữ patch staged ngoài phạm vi. Không migration nếu schema không đổi. Khi cần đóng đăng ký, đặt `PUBLIC_REGISTRATION_ENABLED=false` và `COMMERCIAL_PUBLIC_EMAIL_SIGNUP_ENABLED=false`; giữ dữ liệu đã phát sinh, không rollback database. Nếu quay về điều khoản Owner Pilot, khớp lại phiên bản Backend/Frontend trong khi đăng ký đóng. Kiểm /ready và /frontend-health sau mỗi bước.
