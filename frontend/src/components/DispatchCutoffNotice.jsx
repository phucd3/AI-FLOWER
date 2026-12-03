import { Link } from 'react-router-dom'
import { vietnamDateTime } from '../utils/vietnamTime'

export default function DispatchCutoffNotice({ cutoff, seller = false, products = [] }) {
  if (!cutoff) return null
  if (cutoff.state === 'WARNING') {
    return <p role="status">Chưa có tài xế nhận kiện. Thời điểm dừng điều phối {vietnamDateTime(cutoff.cutoff_at)}.</p>
  }
  const messages = {
    CANCELLED: seller ? 'Kiện đã hủy vì không có tài xế. Tồn kho đã được giải phóng.' : 'Hệ thống đã hủy kiện vì không có tài xế.',
    REFUNDED: seller ? 'Kiện đã hủy và hoàn tiền. Tồn kho đã được giải phóng.' : 'Hệ thống đã hủy kiện vì không có tài xế và đã ghi nhận hoàn tiền.',
    REVIEW: seller ? 'Đã dừng giao vì không có tài xế. Giữ hàng cho đến khi đối soát xong.' :
        ['PAYOS_REFUND', 'REFUND_EXISTS'].includes(cutoff.reason)
          ? 'Đã dừng giao vì không có tài xế. Đang chờ đối soát hồ sơ hoàn tiền.'
          : 'Đã dừng giao vì không có tài xế. Đang đối soát thanh toán.',
  }
  return <div role="status">
    <p>{messages[cutoff.state]}</p>
    {['CANCELLED', 'REFUNDED'].includes(cutoff.state) && products.map(product =>
      <p key={product.product_id}><Link to={`/product/${product.product_id}`}>Đặt lại {product.product_name}</Link></p>)}
  </div>
}
