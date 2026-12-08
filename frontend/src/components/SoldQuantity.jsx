import { soldQuantityLabel } from '../utils/storefrontProduct'
import './catalog-search.css'

const explanation = 'Số lượng từ kiện giao thành công đã thanh toán và đối soát; không tính đơn hủy, trả hàng, hoàn tiền hàng hoặc chưa xác minh.'

export default function SoldQuantity({ value, className = '' }) {
  return <span className={`productSold ${className}`} title={explanation}>
    {soldQuantityLabel(value)}<span className="catalogSrOnly">. {explanation}</span>
  </span>
}
