# Nghiệm thu camera Visual Search trên TEST

Fixture dựng UI từ worktree hiện tại với Caddy đã lưu cục bộ. Các API chỉ trả dữ liệu thử cố định. Phạm vi là camera và thao tác ảnh trên thiết bị. Dùng báo cáo E2E model/API/PostgreSQL riêng cho kết quả tìm ảnh.

## Webcam desktop

Từ gốc worktree, giữ cửa sổ PowerShell này mở trong lúc kiểm thử.

```powershell
$deviceEvidence = 'output/marketplace-upgrade/camera-manual-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
node frontend/e2e/standalone-camera-https.mjs $deviceEvidence --serve
```

Copy URL HTTPS và leaf SPKI từ phần in ra. Trong một cửa sổ PowerShell khác, mở Chrome bằng profile tạm dành cho TEST.

```powershell
$cameraTarget = '<url in ra>'
$cameraLeafPin = '<chromeLeafSPKI in ra>'
$cameraProfile = Join-Path $env:TEMP ('aiflower-camera-' + [Guid]::NewGuid().ToString('N'))
& 'C:/Program Files/Google/Chrome/Application/chrome.exe' "--user-data-dir=$cameraProfile" "--ignore-certificate-errors-spki-list=$cameraLeafPin" $cameraTarget
```

Chrome chỉ xử lý ngoại lệ chứng chỉ cho leaf đã xác minh trong profile thử. Dừng fixture bằng Ctrl+C sau khi kiểm thử. Phiên chạy có giới hạn 30 phút.

## Android và iOS trên Wi-Fi riêng

Dùng máy chạy fixture và điện thoại trên cùng mạng riêng đã được phép kiểm thử. Lấy IPv4 của đúng giao diện Wi-Fi. Harness chỉ nhận IPv4 RFC 1918 được gán trên máy và bind đúng địa chỉ được chỉ định. Dùng `--check-lan` thay `--serve-lan` để chạy kiểm tra TLS và xác thực từ máy chủ rồi tự dọn.

```powershell
Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias 'Wi-Fi' | Select-Object IPAddress
$cameraLan = '<IPv4 LAN riêng của máy>'
$cameraLanEvidence = 'output/marketplace-upgrade/camera-lan-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
node frontend/e2e/standalone-camera-https.mjs $cameraLanEvidence --serve-lan $cameraLan
```

- Giữ URL, user và mật khẩu ngẫu nhiên trong terminal TEST. Dùng hộp thoại xác thực HTTPS trên thiết bị. Không ghi mật khẩu vào URL, báo cáo hoặc trình thu trace. Thiếu hoặc sai mật khẩu trả 401, và mọi POST đều trả 405.
- Chuyển `test-ca-public.crt` cho thiết bị thử qua kênh do chủ thiết bị quản lý. So SHA‑256 từ nguồn với bản đã chuyển trước khi cấp trust. Trên Android chọn mục tin cậy CA phù hợp với browser và bản hệ điều hành. Trên iOS bật SSL trust cho đúng chứng chỉ TEST đã cài. Gỡ đúng chứng chỉ TEST sau phiên. Nếu chính sách thiết bị cấm cài CA, giữ BLOCKED cho thiết bị đó. [Hướng dẫn chứng chỉ Android](https://support.google.com/pixelphone/answer/2844832) · [Hướng dẫn SSL trust của Apple](https://support.apple.com/en-us/102390)
- Nếu điện thoại bị cô lập trên Wi-Fi hoặc firewall chặn, giữ BLOCKED và dùng một mạng TEST riêng đã được duyệt. Giữ nguyên firewall và cấu hình router trong lượt này. Fixture chỉ trả nội dung thử, giới hạn phương thức và không nối Backend LIVE/Academic.

## Checklist và biên nhận

1. Ghi revision, SHA-256 của bản build, model thiết bị, Android/iOS/Windows, tên và version trình duyệt, thời điểm. Kiểm tra deep link, refresh, xác thực gateway LAN và secure context.
2. Dùng ảnh in hoặc vật thử đã được phép. Camera chỉ hỏi quyền sau khi chọn **Cho phép camera**. Từ chối rồi xác nhận file picker. Cấp quyền trong profile thử và kiểm preview camera sau.
3. Kiểm chụp, retake, crop và xoay. Kiểm đổi lens nếu thiết bị có camera khác. Kiểm ảnh dọc/ngang và EXIF bằng một file thử có chiều xoay được biết trước.
4. Đóng camera và dùng Back khi preview đang chạy. Xác minh đèn/biểu tượng camera tắt. Ghi rõ ca không áp dụng nếu thiết bị chỉ có một camera hoặc không có flash.
5. Ghi từng ca PASS/FAIL/BLOCKED và lỗi đã che dữ liệu. Giữ ngoài hồ sơ ảnh người, ảnh riêng, mật khẩu, token, cookie và vector. Đóng browser thử, dừng fixture và gỡ CA TEST khỏi thiết bị.

Ngày 17/12/2026, HTTPS loopback và webcam ảo PASS. Probe từ máy chủ qua địa chỉ Wi-Fi riêng PASS TLS, 401 cho thiếu/sai mật khẩu, 200 khi xác thực và 405 cho ba POST. Fixture đã tự dọn. Camera thật trên cả ba hệ điều hành và đường truy cập từ điện thoại vẫn chờ thiết bị và phiên do chủ dự án xác nhận. [Loopback browser](../output/marketplace-upgrade/device-87a8fda-final-loopback-105053Z/receipt.json) · [Private LAN transport](../output/marketplace-upgrade/device-87a8fda-final-lan-105055Z/receipt.json)
