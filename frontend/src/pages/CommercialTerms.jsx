import { commercialTermsPublication, commercialTermsVersion, PUBLIC_REGISTRATION_TERMS_VERSION } from '../utils/commercialTerms'

const MAP_DISCLOSURE = 'Khi bạn mở bản đồ, trình duyệt tải các ô bản đồ cho khu vực đang xem. AI FLOWER dùng VIETMAP làm lớp bản đồ chính khi có cấu hình phù hợp. Nếu chưa có cấu hình phù hợp, lớp mặc định là OpenStreetMap. Khi lớp bản đồ đang dùng không tải được, bản đồ có thể chuyển sang OpenFreeMap, sử dụng dữ liệu OpenStreetMap và ghi công OpenMapTiles. Nhà cung cấp lớp bản đồ có thể nhận địa chỉ IP, thông tin kỹ thuật của yêu cầu và thông tin về khu vực bản đồ đang xem. Trình duyệt chỉ yêu cầu quyền truy cập vị trí thiết bị khi bạn chọn dùng vị trí hiện tại. Bạn có thể từ chối và ghim thủ công. Tọa độ đã chọn được lưu khi bạn lưu địa chỉ hoặc hồ sơ cửa hàng.'
const DELIVERY_EVIDENCE = 'Driver và Admin có thẩm quyền dùng vị trí chuyến giao, OTP và ảnh chứng từ để xác minh giao nhận. Vui lòng chụp kiện hàng hoặc chứng từ cần thiết, tránh ghi hình người, giấy tờ tùy thân hoặc thông tin không liên quan.'

const CONTENT = [
  ['Phạm vi Owner Pilot', [
    'AI FLOWER vận hành thương mại tại aiflower.id.vn. Trong giai đoạn Owner Pilot, chỉ các tài khoản do Owner kiểm soát và được cấp quyền mới tham gia. Đơn đủ điều kiện được xử lý như đơn thật. Người dùng cần cung cấp thông tin chính xác, bảo mật mật khẩu và chỉ cung cấp mã giao hàng khi đã kiểm tra kiện hàng.',
    'Customer đặt hàng và xác nhận nhận hàng. Seller chịu trách nhiệm về thông tin, giá, tồn kho và khả năng chuẩn bị sản phẩm. Driver chỉ dùng thông tin giao hàng và ảnh chứng từ cho chuyến được giao. Admin quản trị quyền và kiểm tra chứng từ, giao dịch, khiếu nại và đối soát.',
    'Người đăng ký xác nhận phiên bản điều khoản hiện hành và xác minh địa chỉ email qua OTP hoặc Google khi phương thức đó khả dụng. Đăng ký qua Google dành cho Customer. Seller và Driver phải chờ Admin duyệt hồ sơ trước khi sử dụng chức năng nghiệp vụ.',
  ]],
  ['Giá, thanh toán và giao hàng', [
    'Trước khi xác nhận đơn, Customer kiểm tra sản phẩm, người nhận, địa chỉ, khung giao, giá và phí. Báo giá phụ thuộc tuyến đường, lịch giao và khả năng cung ứng. Nếu báo giá hoặc giỏ thay đổi, hệ thống yêu cầu xác nhận lại. Phí Standard bằng 60% Express trên từng kiện. Mục tiêu Express là 120 phút kể từ lúc đơn được xác nhận.',
    'Chỉ sử dụng phương thức thanh toán hiển thị tại checkout. Với COD, thanh toán theo số tiền được xác nhận khi nhận hàng. Khi payOS được mở, dùng liên kết thanh toán được tạo cho chính đơn và kiểm tra tên người nhận, số tiền và mã đơn trước khi chuyển. Hệ thống xác nhận theo chứng từ hoặc thông báo đã xác minh. Nếu ngân hàng đã trừ tiền mà đơn còn chờ, liên hệ hỗ trợ trước khi thử lại.',
    'Yêu cầu hủy, đổi hoặc hoàn tiền cần kèm mã đơn. Admin kiểm tra trạng thái chuẩn bị và bàn giao, chứng từ, số tiền đã thu và kênh thanh toán trước khi quyết định. Quy trình này không làm giảm các quyền của người mua theo quy định áp dụng. Customer có thể xác nhận số lượng thực nhận, phản ánh thiếu hoặc sai hàng và đánh giá đơn đã nhận.',
  ]],
  ['Dữ liệu và mục đích sử dụng', [
    'AI FLOWER xử lý tên, email, thông tin vai trò, hồ sơ đăng ký và dữ liệu đăng nhập để xác thực, xét duyệt và quản lý quyền. Hệ thống dùng cookie phiên bảo mật để duy trì đăng nhập. Với Google, hệ thống dùng thông tin định danh tài khoản, hồ sơ cơ bản và trạng thái xác minh email cho đăng nhập hoặc liên kết. Resend xử lý địa chỉ email và nội dung thư để gửi mã xác thực hoặc khôi phục tài khoản.',
    'Tên, điện thoại, địa chỉ và tọa độ giao nhận được dùng để báo giá, phân công và giao hàng. Nếu người dùng chọn tìm địa chỉ, VIETMAP xử lý nội dung địa chỉ để đưa ra gợi ý. VIETMAP cũng xử lý các điểm tọa độ cần thiết cho định tuyến.',
    MAP_DISCLOSURE,
    DELIVERY_EVIDENCE,
    'AI FLOWER lưu trạng thái đơn, mã tham chiếu, số tiền, thông tin đối soát và hồ sơ hoàn tiền để vận hành và kiểm tra giao dịch. Khi chức năng rút doanh thu Seller khả dụng, bên vận hành dùng thông tin tài khoản nhận tiền để xác minh người thụ hưởng và đối soát chi trả. payOS xử lý yêu cầu và trạng thái thanh toán khi được bật. Tổng hợp MIS phân biệt giao dịch Owner Pilot và hoạt động khách độc lập.',
    'Khi bật Gemini, hệ thống gửi các thuộc tính hoa và sở thích đã chuẩn hóa cho chức năng tìm kiếm, tư vấn và lời chúc. Vision chỉ xử lý ảnh hoa đã duyệt cho tài khoản được phép. Vui lòng không nhập thông tin định danh vào nội dung tư vấn hoặc ảnh hoa. Kết quả AI là gợi ý, cần đối chiếu giá, tồn kho và lịch giao tại checkout.',
  ]],
  ['Lưu giữ, chia sẻ và quyền của người dùng', [
    'AI FLOWER giới hạn quyền truy cập theo vai trò. Nhà cung cấp hạ tầng và dịch vụ được sử dụng theo từng mục đích nêu trên. Dữ liệu có thể được xử lý tại các khu vực đặt hạ tầng của nhà cung cấp. Người dùng được thông báo về phạm vi áp dụng trước khi chức năng liên quan được mở cho pilot.',
    'Hồ sơ đăng ký chưa xác minh hết hiệu lực sau 24 giờ. Tác vụ dọn định kỳ xóa hồ sơ hết hạn và bản ghi OTP đăng ký đã hết hạn quá 24 giờ khi luồng đăng ký đang bật. Mẫu GPS thông thường của tài xế có ngưỡng lưu giữ 30 ngày. Tác vụ dọn chạy mỗi 24 giờ, giữ mẫu của tài xế còn chuyến hoạt động và xử lý các mẫu quá hạn đủ điều kiện vào lần chạy tiếp theo.',
    'Người dùng có thể yêu cầu thông tin về xử lý dữ liệu, truy cập, chỉnh sửa, xóa, hạn chế xử lý hoặc rút lại sự đồng ý khi áp dụng. Gửi yêu cầu qua email hỗ trợ với mô tả ngắn và mã đơn nếu liên quan. AI FLOWER sẽ xác minh người yêu cầu, xem xét phạm vi xử lý và giải thích nghĩa vụ giữ hồ sơ nếu có.',
  ]],
  ['Thống kê và nghiên cứu', [
    'AI FLOWER có thể giữ số liệu thống kê MIS đã được ẩn danh để nghiên cứu, phân tích và cải thiện hệ thống. Trước khi giữ cho các mục đích này, dữ liệu được tổng hợp và loại bỏ thông tin cho phép nhận dạng hoặc liên kết lại với một cá nhân. Báo cáo vận hành và CSV có mã tham chiếu vẫn được quản lý theo quyền truy cập và thời hạn của hồ sơ tương ứng.',
  ]],
]

export default function CommercialTerms() {
  const { operator, address, support, validSupport, periods, approved } = commercialTermsPublication(import.meta.env)
  const version = commercialTermsVersion(import.meta.env)
  const publicRegistration = version === PUBLIC_REGISTRATION_TERMS_VERSION
  const sections = publicRegistration ? [
    ['Phạm vi đăng ký và giao dịch', [
      'AI FLOWER vận hành thương mại tại aiflower.id.vn. Khi đăng ký email công khai được mở, người dùng có email hợp lệ có thể đăng ký làm Khách hàng, Người bán hoặc Tài xế. Khách hàng được kích hoạt sau khi xác thực mã OTP. Người bán và Tài xế phải xác thực email và chờ Admin duyệt hồ sơ trước khi sử dụng chức năng nghiệp vụ.',
      'Đặt hàng và thanh toán trong giai đoạn thử nghiệm dành cho tài khoản được cấp quyền riêng theo giới hạn của Owner Pilot. Đơn đủ điều kiện được xử lý như đơn thật. Người dùng cần cung cấp thông tin chính xác, bảo mật mật khẩu và chỉ cung cấp mã giao hàng khi đã kiểm tra kiện hàng.',
      CONTENT[0][1][1],
      'Người đăng ký đồng ý điều khoản hiện hành trước khi gửi yêu cầu. Nếu đăng ký qua Google được mở riêng, phương thức đó chỉ dành cho tài khoản Khách hàng.',
    ]],
    CONTENT[1],
    ['Dữ liệu và mục đích sử dụng', [
      CONTENT[2][1][0],
      'Tên, điện thoại, địa chỉ và tọa độ giao nhận được dùng để lưu điểm giao nhận, báo giá, phân công và giao hàng. Khi người dùng nhập địa chỉ, AI FLOWER gửi nội dung trường địa chỉ và khu vực đến VIETMAP để gợi ý và xác định tọa độ. Tên người nhận và số điện thoại được nhập ở các trường riêng. VIETMAP xử lý các tọa độ cần thiết để tính tuyến xe máy, quãng đường và thời gian dự kiến.',
      MAP_DISCLOSURE,
      DELIVERY_EVIDENCE,
      ...CONTENT[2][1].slice(4),
    ]],
    ...CONTENT.slice(3),
  ] : CONTENT

  return <main className="page" style={{ maxWidth: 820 }}>
    <article aria-labelledby="commercial-terms-title" data-terms-version={version} data-terms-approved={approved}
      style={{ lineHeight: 1.65, overflowWrap: 'anywhere' }}>
      <h1 id="commercial-terms-title">Điều khoản thương mại và quyền riêng tư</h1>
      <p>Phiên bản <strong>{version}</strong></p>
      {!approved && <p role="status"><strong>Bản dự thảo chờ Owner duyệt.</strong></p>}
      {sections.map(([title, paragraphs]) => <section key={title}>
        <h2>{title}</h2>
        {paragraphs.map(paragraph => <p key={paragraph}>{paragraph}</p>)}
      </section>)}
      <section>
        <h2>Thời hạn lưu hồ sơ giao dịch</h2>
        {approved ? <>
          <ul>
            <li>Hồ sơ đơn hàng thông thường được lưu {periods.orders} tháng kể từ khi đơn được đóng.</li>
            <li>Hình ảnh và chứng từ giao nhận thông thường được lưu {periods.evidence} tháng kể từ khi giao nhận kết thúc.</li>
            <li>Hồ sơ thanh toán, hoàn tiền và đối soát thuộc diện lưu giữ 10 năm được lưu {periods.payments} tháng, tính từ mốc áp dụng cho loại hồ sơ. Hồ sơ khác được lưu theo thời hạn phù hợp với mục đích xử lý và quy định pháp luật.</li>
          </ul>
          <p>Bên vận hành rà soát hồ sơ giao dịch đến hạn để xác định hồ sơ đủ điều kiện xóa hoặc ẩn danh. Hồ sơ đang có tranh chấp hoặc thuộc nghĩa vụ lưu giữ theo pháp luật có thể được giữ lâu hơn cho đến khi căn cứ lưu giữ kết thúc.</p>
        </> : <p>Thời hạn lưu hồ sơ đơn hàng, chứng từ giao nhận và thanh toán đang chờ Owner xác nhận.</p>}
      </section>
      <section>
        <h2>Bên vận hành và hỗ trợ</h2>
        <p>{operator || 'Tên bên vận hành chờ xác nhận'}</p>
        <p>{address || 'Địa chỉ liên hệ chờ xác nhận'}</p>
        <p>Website chính thức <a href="https://aiflower.id.vn">aiflower.id.vn</a></p>
        {validSupport ? <p><a href={`mailto:${support}`}>{support}</a></p> : <p>Địa chỉ email hỗ trợ và tiếp nhận yêu cầu dữ liệu chờ xác nhận.</p>}
        <p>Nếu cần yêu cầu hỗ trợ, hãy gửi mã đơn và mô tả ngắn. Giữ bí mật mật khẩu, mã OTP và thông tin thẻ.</p>
      </section>
    </article>
  </main>
}
