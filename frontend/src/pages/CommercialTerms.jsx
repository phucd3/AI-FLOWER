import { commercialTermsPublication } from '../utils/commercialTerms'

const CONTENT = [
  ['Phạm vi Owner Pilot', [
    'AI FLOWer vận hành thương mại tại aiflower.id.vn. Trong giai đoạn Owner Pilot, chỉ các tài khoản do Owner kiểm soát và được cấp quyền mới tham gia. Đơn đủ điều kiện được xử lý như đơn thật. Người dùng cần cung cấp thông tin chính xác, bảo mật mật khẩu và chỉ cung cấp mã giao hàng khi đã kiểm tra kiện hàng.',
    'Customer đặt hàng và xác nhận nhận hàng. Seller chịu trách nhiệm về thông tin, giá, tồn kho và khả năng chuẩn bị sản phẩm. Driver chỉ dùng thông tin giao hàng và ảnh chứng từ cho chuyến được giao. Admin quản trị quyền và kiểm tra chứng từ, giao dịch, khiếu nại và đối soát.',
  ]],
  ['Giá, thanh toán và giao hàng', [
    'Trước khi xác nhận đơn, Customer kiểm tra sản phẩm, người nhận, địa chỉ, khung giao, giá và phí. Báo giá phụ thuộc tuyến đường, lịch giao và khả năng cung ứng. Nếu báo giá hoặc giỏ thay đổi, hệ thống yêu cầu xác nhận lại. Phí Standard bằng 60% Express trên từng kiện. Mục tiêu Express là 120 phút kể từ lúc đơn được xác nhận.',
    'Chỉ sử dụng phương thức thanh toán hiển thị tại checkout. Với COD, thanh toán theo số tiền được xác nhận khi nhận hàng. Khi payOS được mở, dùng liên kết thanh toán được tạo cho chính đơn và kiểm tra tên người nhận, số tiền và mã đơn trước khi chuyển. Hệ thống xác nhận theo chứng từ hoặc thông báo đã xác minh. Nếu ngân hàng đã trừ tiền mà đơn còn chờ, liên hệ hỗ trợ trước khi thử lại.',
    'Yêu cầu hủy, đổi hoặc hoàn tiền cần kèm mã đơn. Admin kiểm tra trạng thái chuẩn bị và bàn giao, chứng từ, số tiền đã thu và kênh thanh toán trước khi quyết định. Quy trình này không làm giảm các quyền của người mua theo quy định áp dụng. Customer có thể xác nhận số lượng thực nhận, phản ánh thiếu hoặc sai hàng và đánh giá đơn đã nhận.',
  ]],
  ['Dữ liệu và mục đích sử dụng', [
    'AI FLOWer xử lý tên, email, thông tin vai trò và dữ liệu đăng nhập để xác thực và quản lý quyền. Với Google, hệ thống dùng thông tin định danh tài khoản, hồ sơ cơ bản và trạng thái xác minh email cho đăng nhập hoặc liên kết. Resend xử lý địa chỉ email và nội dung thư để gửi mã xác thực hoặc khôi phục tài khoản.',
    'Tên, điện thoại, địa chỉ và tọa độ giao nhận được dùng để báo giá, phân công và giao hàng. VIETMAP xử lý các điểm tọa độ cần thiết cho định tuyến. Driver và Admin có thẩm quyền dùng vị trí chuyến giao, OTP và ảnh chứng từ để xác minh giao nhận. Vui lòng chụp kiện hàng hoặc chứng từ cần thiết, tránh ghi hình người, giấy tờ tùy thân hoặc thông tin không liên quan.',
    'AI FLOWer lưu trạng thái đơn, mã tham chiếu, số tiền, thông tin đối soát và hồ sơ hoàn tiền để vận hành và kiểm tra giao dịch. payOS xử lý yêu cầu và trạng thái thanh toán khi được bật. AI FLOWer không yêu cầu nhập mã bảo mật thẻ vào website. Tổng hợp MIS phân biệt giao dịch Owner Pilot và hoạt động khách độc lập.',
    'Khi bật Gemini, hệ thống gửi các thuộc tính hoa và sở thích đã chuẩn hóa cho chức năng tìm kiếm, tư vấn và lời chúc. Vision chỉ xử lý ảnh hoa đã duyệt cho tài khoản được phép. Vui lòng không nhập thông tin định danh vào nội dung tư vấn hoặc ảnh hoa. Kết quả AI là gợi ý, cần đối chiếu giá, tồn kho và lịch giao tại checkout.',
  ]],
  ['Lưu giữ, chia sẻ và quyền của người dùng', [
    'AI FLOWer giới hạn quyền truy cập theo vai trò. Nhà cung cấp hạ tầng và dịch vụ được sử dụng theo từng mục đích nêu trên. Dữ liệu có thể được xử lý tại các khu vực đặt hạ tầng của nhà cung cấp. Người dùng được thông báo về phạm vi áp dụng trước khi chức năng liên quan được mở cho pilot.',
    'Hồ sơ đăng ký chưa xác minh hết hiệu lực sau 24 giờ. Job dọn dữ liệu xóa hồ sơ hết hạn và bản ghi OTP đăng ký đã hết hạn quá 24 giờ khi luồng đăng ký đang bật. Ngưỡng lưu giữ mẫu vị trí tài xế là 30 ngày. Job chạy mỗi 24 giờ và giữ mẫu của tài xế còn chuyến hoạt động. Mẫu quá hạn đủ điều kiện được dọn vào lần chạy tiếp theo.',
    'Người dùng có thể yêu cầu thông tin về xử lý dữ liệu, truy cập, chỉnh sửa, xóa, hạn chế xử lý hoặc rút lại sự đồng ý khi áp dụng. Hãy gửi yêu cầu qua kênh hỗ trợ bên dưới và chỉ cung cấp thông tin cần thiết để xác minh. AI FLOWer sẽ giải thích phạm vi xử lý được yêu cầu và các hồ sơ cần giữ theo nghĩa vụ áp dụng.',
  ]],
]

export default function CommercialTerms() {
  const { operator, address, support, validSupport, periods, approved } = commercialTermsPublication(import.meta.env)

  return <main className="page" style={{ maxWidth: 820 }}>
    <article aria-labelledby="commercial-terms-title" style={{ lineHeight: 1.65, overflowWrap: 'anywhere' }}>
      <h1 id="commercial-terms-title">Điều khoản thương mại và quyền riêng tư</h1>
      <p>Phiên bản <strong>owner-pilot-2026-11-v1</strong></p>
      {!approved && <p role="status"><strong>Bản dự thảo chờ Owner duyệt.</strong></p>}
      {CONTENT.map(([title, paragraphs]) => <section key={title}>
        <h2>{title}</h2>
        {paragraphs.map(paragraph => <p key={paragraph}>{paragraph}</p>)}
      </section>)}
      <section>
        <h2>Thời hạn lưu hồ sơ giao dịch</h2>
        {approved ? <>
          <ul>
            <li>Hồ sơ đơn hàng được lưu {periods.orders} tháng kể từ khi đơn được đóng.</li>
            <li>Ảnh và chứng từ giao nhận được lưu {periods.evidence} tháng kể từ khi giao nhận kết thúc.</li>
            <li>Hồ sơ thanh toán, hoàn tiền và đối soát được lưu {periods.payments} tháng kể từ khi hoàn tất đối soát.</li>
          </ul>
          <p>Khi hết hạn, bên vận hành xem xét xóa hoặc ẩn danh hồ sơ. Hồ sơ có thể được giữ lâu hơn nếu cần giải quyết khiếu nại đang mở hoặc đáp ứng nghĩa vụ lưu giữ áp dụng.</p>
        </> : <p>Thời hạn lưu hồ sơ đơn hàng, chứng từ giao nhận và thanh toán đang chờ Owner xác nhận.</p>}
      </section>
      <section>
        <h2>Bên vận hành và hỗ trợ</h2>
        <p>{operator || 'Tên bên vận hành chờ xác nhận'}</p>
        <p>{address || 'Địa chỉ liên hệ chờ xác nhận'}</p>
        {validSupport ? <p><a href={`mailto:${support}`}>{support}</a></p> : <p>Địa chỉ email hỗ trợ và tiếp nhận yêu cầu dữ liệu chờ xác nhận.</p>}
        <p>Nếu cần yêu cầu hỗ trợ, hãy gửi mã đơn và mô tả ngắn. Giữ bí mật mật khẩu, mã OTP và thông tin thẻ.</p>
      </section>
    </article>
  </main>
}
