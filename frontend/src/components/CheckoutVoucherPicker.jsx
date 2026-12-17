import { useRef } from 'react'

const currency = new Intl.NumberFormat('vi-VN')
const savingsText = value => currency.format(value) + ' ₫'

export default function CheckoutVoucherPicker({ count, savings, children }) {
  const dialog = useRef(null)
  return <>
    <button className="secondary" type="button" aria-haspopup="dialog" onClick={() => dialog.current.showModal()}>
      Chọn voucher{count > 0 && ` · ${count} đã chọn`}
    </button>
    <dialog ref={dialog} className="checkoutVoucherPicker" aria-labelledby="checkout-voucher-title">
      <div className="voucherPickerFrame">
        <header>
          <h2 id="checkout-voucher-title">Voucher thanh toán</h2>
          <button type="button" className="secondary" aria-label="Đóng chọn voucher" onClick={() => dialog.current.close()}>Đóng</button>
        </header>
        <div className="voucherPickerBody">{children}</div>
        <footer>
          <p role="status"><strong>{count} voucher đã chọn</strong>
            <span>Tổng giảm cho nhóm chưa đặt {savingsText(savings)}</span></p>
          <button type="button" className="primary" onClick={() => dialog.current.close()}>Đồng ý</button>
        </footer>
      </div>
    </dialog>
  </>
}
