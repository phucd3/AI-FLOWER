import { soldQuantityLabel } from '../utils/storefrontProduct'
import './catalog-search.css'

const explanation = 'Số lượng từ kiện giao thành công, biên nhận xác nhận và chứng cứ thanh toán; độc lập với thời điểm quyết toán Seller; không tính đơn hủy, trả hàng, hoàn tiền hàng hoặc chưa xác minh.'

export default function SoldQuantity({ value, status, className = '' }) {
  return <span className={`productSold ${className}`} title={explanation}>
    {soldQuantityLabel(value,status)}<span className="catalogSrOnly">. {explanation}</span>
  </span>
}
