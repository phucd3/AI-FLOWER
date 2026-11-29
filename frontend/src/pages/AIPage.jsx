import AIChat from '../components/AIChat'
import { COMMERCIAL_LIVE } from '../services/api'
export default function AIPage() {
  if (COMMERCIAL_LIVE) return null
  return <main className="aiPage">
    <div>
      <h1>Trợ lý chọn hoa</h1>
      <p>Mô tả dịp tặng, ngân sách hoặc loại hoa bạn muốn. Bạn cũng có thể tải ảnh mẫu để tìm theo tông màu.</p>
    </div>
    <AIChat full />
  </main>
}
