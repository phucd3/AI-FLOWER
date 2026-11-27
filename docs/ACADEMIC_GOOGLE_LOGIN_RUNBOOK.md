# Google Login trên AI FLOWer Academic Demo

Bản này hợp nhất Social Login RC 20261124.7 với hotfix tên miền RC 20261124.5. Phạm vi triển khai là Railway project `thriving-freedom`, environment `academic-demo`, backend `AI-FLOWER` và storefront Academic. Chờ Owner duyệt trước khi áp dụng biến, migration hoặc triển khai.

## Google Cloud

Đối chiếu Web application client trong project `ai-flower-515810` với các giá trị sau.

- JavaScript origin `https://aiflower.id.vn`.
- Redirect URI `https://aiflower.id.vn/api/v1/auth/social/google/callback` chính xác từng ký tự. Backend dùng cùng URI khi gửi yêu cầu cấp quyền và đổi mã. [Google OAuth Web Server Applications](https://developers.google.com/identity/protocols/oauth2/web-server)
- Audience External, trạng thái Testing, tài khoản thử đã được thêm. Scope `openid email profile`.

Google Login bắt đầu và hoàn tất trên `aiflower.id.vn` để cookie OAuth host-only đi cùng callback. Hostname Railway vẫn phục vụ storefront và đăng nhập email/mật khẩu.

## Backend Variables

Mở Railway → `thriving-freedom` → `academic-demo` → `AI-FLOWER` → **Variables**. Owner dán giá trị gốc trực tiếp, bỏ dấu nháy và khoảng trắng thừa, rồi dùng **Seal** cho Client Secret nếu Railway cung cấp tùy chọn này. Railway lưu thay đổi biến vào staged changes. Chỉ chọn **Deploy** ở bước đã duyệt. [Railway Variables](https://docs.railway.com/variables)

```dotenv
SOCIAL_GOOGLE_CLIENT_ID=<Web Client ID kết thúc bằng .apps.googleusercontent.com>
SOCIAL_GOOGLE_CLIENT_SECRET=<Client Secret nguyên văn của cùng Web client>
SOCIAL_GOOGLE_REDIRECT_ORIGIN=https://aiflower.id.vn
SOCIAL_GOOGLE_ENABLED=false
SOCIAL_GOOGLE_SIGNUP_ENABLED=false
SOCIAL_GOOGLE_SIGNUP_ALLOWLIST=[]
SOCIAL_FACEBOOK_ENABLED=false
```

Chuyển `SOCIAL_GOOGLE_ENABLED=true` sau khi migration thành công và cả backend lẫn storefront đã qua smoke test. Railway Academic đã có schema OAuth, nên bản cập nhật allowlist chỉ cần triển khai ứng dụng. Chỉ đặt `SOCIAL_GOOGLE_SIGNUP_ENABLED=true` sau khi Owner duyệt phạm vi. Nhập `SOCIAL_GOOGLE_SIGNUP_ALLOWLIST` vào Backend Variables dưới dạng mảng JSON chứa từng địa chỉ Google cụ thể đã được duyệt, ví dụ `["approved-tester@example.com"]`. Dùng các tài khoản thử trong Google Cloud và danh sách riêng của ứng dụng. Mỗi địa chỉ phải là Gmail đã xác minh hoặc email Workspace đã xác minh có claim `hd` khớp domain email. Giữ danh sách chỉ trong Railway và để trống `[]` khi chưa duyệt.

`ACADEMIC_SIGNUP_DOMAIN` kiểm soát các luồng email/OTP hiện hành. Google dùng allowlist riêng và luôn tạo Customer. Email trùng yêu cầu Customer hoặc Seller đăng nhập bằng mật khẩu rồi xác nhận lại mật khẩu trong phần cài đặt để liên kết. Tài khoản đã liên kết được nhận diện bằng Google `sub`. Admin và Driver dùng email/mật khẩu.

Đối chiếu giá trị hiện hành của `CORS_FRONTEND_ORIGINS` với `https://ai-flower-frontend-academic-demo.up.railway.app,https://aiflower.id.vn`. Thứ tự hai origin có thể hoán đổi. Giữ proxy secret, cấu hình proxy tin cậy, upstream riêng `http://ai-flower.railway.internal:8000`, private networking, DB runtime role và media mount hiện hành. Giữ `PAYOS_ENABLED=false`, `PAYOS_RECONCILIATION_ENABLED=false` và `PAYOS_PILOT_CUSTOMER_IDS=[]`. Để các biến credentials Facebook và payOS trống.

## Backup, migration và triển khai sau phê duyệt

1. Ghi lại deployment ID đang active và có thể rollback cho cả backend lẫn storefront, cấu hình mạng, healthcheck và snapshot biến qua Railway. Đối chiếu revision với hotfix đang phục vụ. Mốc từ hồ sơ hotfix là backend `b7f8401b-aa1d-493b-a179-e24de36f0bb1` và frontend `85e77c40-1c61-42db-9e45-3395ab3cf3b5`.
2. Từ tác vụ được cấp quyền qua private network của Academic, xác minh PostgreSQL 16, extension `vector`, database `ai_flower_academic_demo` và `academic_schema_version.version = '20261124.4'`. Dùng role backup được duyệt để sao lưu bằng `pg_dump -Fc -d ai_flower_academic_demo -f <đường-dẫn-được-bảo-vệ>`. Xác minh checksum và danh mục bằng `pg_restore --list <tệp-backup>`. Diễn tập restore ở database cô lập với `pg_restore --exit-on-error --single-transaction --no-owner --no-acl -d <database-kiểm-thử-cô-lập> <tệp-backup>`. Đối chiếu dữ liệu và quyền khi khôi phục. Giữ bản sao lưu ở kho được mã hóa và giới hạn quyền truy cập.
3. Kiểm tra số nhóm email trùng hoa/thường bằng SQL bên dưới. Nếu có trùng, dừng để Owner rà soát dữ liệu.

```sql
SELECT count(*)
FROM (
    SELECT lower(email)
    FROM public.users
    GROUP BY lower(email)
    HAVING count(*) > 1
) AS duplicates;
```

4. Dùng một job ngắn hạn chạy image backend của RC trong đúng Railway environment. Cấp cho job `ACADEMIC_RAILWAY_PROJECT_ID` và `ACADEMIC_RAILWAY_ENVIRONMENT_ID` bằng UUID đã xác nhận, khớp `RAILWAY_PROJECT_ID` và `RAILWAY_ENVIRONMENT_ID` của target. Job dùng `DATABASE_URL` runtime hiện hành để xác minh đích và `ACADEMIC_MIGRATION_DATABASE_URL` riêng có dạng `postgresql://flower_academic_migrator:<mật-khẩu-URL-encoded>@<cùng-host.railway.internal>:5432/ai_flower_academic_demo`. Giữ DSN migrator trong job và giữ backend phục vụ bằng `flower_academic_api`. Chạy lệnh dưới đây. Thành công sẽ thêm `academic_oauth_attempts`, `academic_social_identities` và unique index `uq_academic_users_email_lower` trong một transaction. Migration có thể chạy lại an toàn.

```sh
python -m app.railway_academic migrate-social-auth
```

5. Triển khai backend và storefront từ đúng ZIP đã duyệt, giữ Google tắt trong lần triển khai đầu. Giữ build arg frontend `VITE_ACADEMIC_DEMO=true` và `VITE_API_BASE=/api/v1` theo Dockerfile. Giữ healthcheck backend `/ready`, cổng backend `8000`, frontend `8080` và các cờ Uvicorn `--no-proxy-headers --no-access-log` của Academic. Kiểm tra cả hai hostname với homepage, danh mục, đăng nhập email của bốn vai trò và API `/ready`.
6. Bật Google bằng thay đổi biến đã duyệt. Kiểm tra endpoint `/api/v1/auth/social/providers` trả `["google"]` trong trường `providers` trên domain chính. Dùng Google test user để xác nhận callback, tài khoản Customer mới đúng domain nếu signup đã bật, đăng nhập lại, đăng xuất và luồng liên kết có xác nhận mật khẩu cho tài khoản hiện có. Kiểm tra fallback đăng nhập email, phân quyền và một giao dịch DEMO. Sau các bước này mới chuyển `GOOGLE_LOGIN_READY=true`.

## Rollback

- Nếu vấn đề chỉ ở Google Login, đặt `SOCIAL_GOOGLE_ENABLED=false` và áp dụng thay đổi Backend Variables sau khi được duyệt. Nếu có sự cố rộng hơn, rollback về *deployment đã xác minh của hotfix tên miền* và rollback storefront nếu cần. Khôi phục bộ biến tương ứng, bao gồm cả hai CORS origin, rồi kiểm tra `/ready`, homepage, danh mục, đăng nhập email ở cả hai hostname và thanh toán DEMO. [Railway Deployments](https://docs.railway.com/deployments)
- Giữ các bảng OAuth và unique index khi rollback ứng dụng. Người dùng và liên kết đã tạo vẫn còn để phục hồi sau khi sửa. Migration thất bại sẽ tự rollback transaction. Nếu phát hiện hỏng dữ liệu, phục hồi bản backup vào DB riêng để đối chiếu rồi lập phương án phục hồi có Owner duyệt, tính đến dữ liệu phát sinh sau thời điểm backup.
