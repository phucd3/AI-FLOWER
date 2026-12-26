# Vận hành AI không phát sinh phí inference

## Không gian ảnh cục bộ

Profile tìm ảnh standalone trên Commercial LIVE cần opt-in, phiên Customer đang hoạt động, local visual search và tắt raw Vision uploads. API tìm ảnh dùng giao dịch PostgreSQL chỉ đọc với REPEATABLE READ trong cả hai chế độ. Profile có operational guard tiếp tục cấm public payOS. Profile payOS công khai phải qua quy trình nghiệm thu tài chính riêng.

SigLIP 2 Q4 chạy bằng ONNX Runtime Web 1.31.1 trên CPU của trình duyệt.
Không tải model vào Railway. Ảnh khách chỉ tồn tại trong bộ nhớ thiết bị;
API nhận vector 768 chiều đã chuẩn hóa, không nhận ảnh ở chế độ cục bộ.
Người dùng đồng ý tải khoảng 63 MB weights và 15 MB WASM trước khi chạy.
Cache chỉ chứa model công khai; ảnh/vector không vào lịch sử localStorage.

Namespace bắt buộc gồm model ID, revision, SHA-256 weights và preprocessing
version. Các hằng số ở `image_vector_store.py` và `localImageModel.js` phải khớp.
Không trộn với bảng Gemini text embeddings 1536 chiều. Thay model cần namespace,
benchmark, index và release mới; không sửa descriptor để tái sử dụng vector cũ.

Nguồn weights: [ONNX Community SigLIP 2](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/tree/dedd1e35000301332db9d8d769b3c0f9d5af72ad),
Apache-2.0. Runtime: [ONNX Runtime](https://github.com/microsoft/onnxruntime), MIT.
Weights Q4: 63,267,466 bytes, SHA-256
`03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa`.
Mỗi lượt đọc cache/tải weights đều kiểm checksum trước inference.

## Pipeline index ảnh sản phẩm

1. Xuất metadata ảnh công khai của sản phẩm ACTIVE/shop ACTIVE và fingerprint
   từ `catalog_image_snapshots`. Chỉ dùng ảnh `/media/` đã xác minh SHA từ bytes;
   không dùng ảnh khách, biên nhận, URL tùy ý hoặc dữ liệu tài chính.
2. Manifest là danh sách `{id,file,image_url,image_sha256,catalog_fingerprint}`.
   Tên file cục bộ dạng `8.jpg`; fingerprint lấy từ đúng snapshot đã kiểm.
3. Chạy Vite trên loopback workstation hiện có. Từ `frontend`, chạy
   `node e2e/index-public-catalog-images.mjs manifest.json images-dir weights.onnx output.json http://127.0.0.1:5173`.
   Có thể đặt `CHROME_PATH` trỏ Chrome sẵn có. Tool dùng đúng worker/preprocessing
   của query, kiểm đường dẫn/SHA/weights và chặn request bên ngoài.
4. Trong thao tác release đã được phép, sau backup mã hóa và restore diễn tập,
   chạy `catalog_image_indexing.preflight_public_image_vectors` trong giao dịch
   PostgreSQL read-only, truyền manifest và `verified_image_hashes` là ánh xạ
   URL ảnh công khai sang SHA-256 đo lại trực tiếp từ các byte media đã restore.
   Preview kiểm namespace, 768 chiều, chuẩn vector, SHA-256 media, tính duy nhất
   và fingerprint hiện tại của từng sản phẩm. Nếu có sai khác, dừng lại và tạo
   embedding mới từ snapshot đã xác minh. Chạy preview sát thời điểm import.
   Trong giao dịch release được duyệt riêng,
   migration owner áp dụng `20261209_catalog_image_vectors.up.sql`.
   Dùng `catalog_image_indexing.import_public_image_vectors` trong transaction
   do caller quản lý, với bản ghi Admin ACTIVE thật. Tool không tự commit.
   Batch lỗi rollback savepoint toàn bộ; kiểm trạng thái index trước commit.
5. Đối chiếu SHA ảnh và fingerprint một lần nữa, xác nhận mọi bảng nghiệp vụ và
   sequence cũ không đổi. Runtime chỉ có SELECT trên bảng index. Chỉ sau gate
   này mới bật `AI_LOCAL_VISUAL_SEARCH_ENABLED=true` trong release đủ điều kiện.

Ảnh cover/gallery/variant đổi sẽ tự loại vector cũ khỏi kết quả. File legacy
32-hex bị ghi đè ngoài ứng dụng tại cùng URL cần kiểm manifest bytes và reindex.
Không có daemon tự ghi index trên LIVE, không tự thuê GPU/nâng hạ tầng.

API lọc ngân sách, loại/màu đã nêu, tồn kho, hạn dùng, capacity và lịch giao
trước cosine ranking. Cosine là độ tương đồng ảnh, không phải độ chắc chắn
nhận diện loài. UI ghi rõ chưa xác nhận loài; không gán nhãn nhận diện từ màu.

## Provider và quota

OpenRouter chỉ gọi URL cố định, model `:free` nằm trong allowlist. Trước mỗi
prompt kiểm metadata model và endpoint: mọi thành phần giá phải bằng 0.
Request giới hạn giá 0, không fallback model/provider; kết quả chỉ nhận khi
cost=0, đúng model, hoàn tất và schema hợp lệ. Không có OpenAI API integration.
Không đổi sang model trả phí khi 429, lỗi mạng hoặc metadata không xác minh.

LIVE yêu cầu `AI_OPENROUTER_PRODUCTION_TERMS_VERIFIED=true` cho provider/model
được review. NVIDIA trial bị chặn production ngay cả khi chỉ gửi dữ liệu công
khai: [API Trial Terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf),
§1.2/1.4 chỉ cho thử nghiệm, không production. Dữ liệu riêng tư cần thêm
allowlist endpoint và account strict ZDR đã xác minh; consent không thay điều
khoản provider. JSON object mode chỉ cho input công khai và vẫn kiểm schema.

Owner xác nhận đã bật strict ZDR ngày 09/12/2026. Kiểm registry chính thức
`/api/v1/endpoints/zdr` lúc 00:46 UTC: endpoint vision miễn phí duy nhất được
liệt kê là Meta qua `google-vertex/global`, có `safety_retention=true`. Endpoint
này chưa đáp ứng strict ZDR; chưa gửi ảnh/câu chữ riêng tư và chưa bật generation
trên LIVE. Trước mỗi private request, adapter yêu cầu registry mới có đúng
model/tag, mọi giá bằng 0 và `safety_retention` đúng bằng false; thiếu metadata
hoặc có safety retention đều từ chối trước upload. Thiết lập tài khoản không
thay thế việc xác minh endpoint. Nguồn: [OpenRouter ZDR](https://openrouter.ai/docs/guides/features/zdr).

Quota bền vững dùng atomic counters PostgreSQL, cooldown 429 và giới hạn một
generation đang chạy mỗi process; không hoàn quota đã gửi, không retry tự động.
Text công khai cache có giới hạn theo provider/model; ảnh không cache.
Gemini chỉ là dự phòng cấu hình, cần xác minh còn free và đủ điều kiện; không
chuyển tự động. Chưa đủ điều kiện thì dùng phản hồi xác định từ catalog.

## Bằng chứng benchmark và giới hạn

Workstation CPU, 50 ảnh thật có nhãn (5 loài, leave-one-out, mỗi query có 9 ảnh
cùng lớp): Q4 Precision@1=0.98, Precision@3=0.9333, Precision@5=0.912,
Recall@5=0.5067, F1@5=0.6514. ONNX Python 2 threads p50=187.7 ms,
p95=196.9 ms, peak process RSS=186.4 MB. Đây không phải benchmark Railway.
Chrome/WASM một thread trên 18 ảnh: khoảng 1.0–1.1 giây inference/ảnh.
Holdout mở rộng loài khó hơn có Precision@1=0.30; không dùng kết quả 50 ảnh
để tuyên bố nhận diện loài đáng tin cậy hoặc độ chính xác toàn catalog LIVE.

Benchmark bổ sung Meta Muse Ember 1.1 Free: mặc định reasoning max đã làm
3 output bị cắt (length/null); giữ nguyên kết quả thất bại này. Cấu hình minimal
effort được model hỗ trợ và giới hạn 2048 output tokens: 17/17 JSON hợp lệ,
13/13 ca loài strict đúng (Precision/Recall/F1=1 trên tập nhỏ này), màu
Precision=0.80, Recall=0.96, F1=0.8727; p50=2691 ms, p95=4739 ms. Loại ảnh catalog
có người khỏi lượt benchmark này. Ảnh mờ bị đánh dấu không chắc chắn, ảnh không
có hoa bị từ chối. Hai bài tiếng Việt tổng hợp (thiệp sinh nhật, ngân sách và
loại hoa bị loại trừ) đúng yêu cầu; mọi lượt xác minh cost=0. Đây là ứng viên
free tốt nhất trong các model đã trả kết quả, không phải cam kết chất lượng
trên mọi ảnh. [Điều khoản Meta](https://dev.meta.ai/legal/terms-of-service) §1
cho phép sản phẩm thương mại; policy vùng và quyền riêng tư vẫn cần thỏa theo
đúng endpoint/account trước khi gửi dữ liệu riêng tư.

NVIDIA: 18 lượt ảnh cost=0, primary đúng 10/14 ca strict (F1=0.80), màu F1=0;
text tiếng Việt có ca thiệp bị cắt từ dù finish_reason=stop. Adapter đã thêm
kiểm đủ trường/kết câu. Qwen Vision Free vắng trong catalog upstream tại lúc
kiểm; Gemma 26B/31B trả quota 429, chưa đủ mẫu để so chất lượng/chọn model.
Không dùng benchmark đó để mở NVIDIA trial trên production.

Baseline Railway trước thay đổi: RAM khoảng 132 MB trung bình/167 MB max,
CPU khoảng 0.003 vCPU trung bình; giới hạn 1 GB/2 vCPU giữ nguyên. Không có
model inference cục bộ trên Railway. Static WASM vẫn chịu băng thông thông
thường của website; miễn phí inference không có nghĩa hạ tầng luôn miễn phí.

Bằng chứng gốc tại `C:/AI-FLOWER.tmp/live-ux-ai-upgrade`, review độc lập tại
`C:/AI-FLOWER.tmp/live-vision-final-critical-review-evidence.log`. Các số liệu
chỉ áp dụng đúng fixture/model/preprocessing đã ghi; LIVE activation còn phải
qua hosted CI, migration/restore và kiểm tra chính tên miền.
