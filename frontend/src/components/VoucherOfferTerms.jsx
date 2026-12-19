import { vietnamDateTime } from '../utils/vietnamTime'

const amount = new Intl.NumberFormat('vi-VN')
const paymentLabels = { COD: 'Thanh toán khi nhận hàng (COD)', PAYOS: 'Thanh toán trước (payOS)' }

export default function VoucherOfferTerms({ voucher }) {
  if (!voucher?.code) return null
  const percentage = voucher.discount_type === 'PERCENTAGE'
  return <dl className="voucherOfferTerms">
    <div><dt>Mã voucher</dt><dd>{voucher.name ? `${voucher.code} · ${voucher.name}` : voucher.code}</dd></div>
    {voucher.discount_value != null && <div><dt>Mức giảm</dt>
      <dd>{amount.format(voucher.discount_value)}{percentage ? '%' : ' ₫'}</dd></div>}
    {voucher.max_discount != null && <div><dt>Giảm tối đa</dt><dd>{amount.format(voucher.max_discount)} ₫</dd></div>}
    {voucher.min_subtotal != null && <div><dt>Tiền hàng tối thiểu</dt><dd>{amount.format(voucher.min_subtotal)} ₫</dd></div>}
    {voucher.ends_at && <div><dt>Hạn dùng</dt><dd>{vietnamDateTime(voucher.ends_at)}</dd></div>}
    {voucher.fulfillment && <div><dt>Áp dụng cho</dt>
      <dd>{voucher.fulfillment.map(method => method === 'EXTERNAL' ? 'Giao qua hãng' : 'Giao nội thành').join(', ')}</dd></div>}
    {voucher.payment_method && paymentLabels[voucher.payment_method] && <div><dt>Thanh toán áp dụng</dt>
      <dd>{paymentLabels[voucher.payment_method]}</dd></div>}
  </dl>
}
