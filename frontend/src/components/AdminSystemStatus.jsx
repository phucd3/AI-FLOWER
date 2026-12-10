import { useEffect, useState } from 'react'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'

export default function AdminSystemStatus({ onNavigate }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const [policy, setPolicy] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => { let active=true;api.adminFinancePolicy().then(value=>{if(active)setPolicy(value)}).catch(()=>{if(active)setError('Chưa tải được chính sách phê duyệt. Hãy mở lại mục này để thử lại.')});return()=>{active=false} },[])
  const ready=storefrontModeStatus==='ready', ops=storefrontMode?.operations
  const flag=value=>!ready?'Chưa xác minh':value===true?'Đang bật':value===false?'Đang tắt':'Chưa xác định'
  return <section className="adminSystemPanel" aria-label="Cấu hình và lịch sử xử lý"><div className="roleCard"><h3>Trạng thái vận hành</h3><p>Thông tin chỉ đọc từ hệ thống. Quyền xử lý COD được xác minh tại từng hồ sơ; trang này không thay đổi khóa giao dịch hay quyền truy cập.</p><dl>
    <div><dt>Chế độ chỉ xem</dt><dd>{flag(storefrontMode?.demo_read_only)}</dd></div>
    <div><dt>Đặt hàng COD</dt><dd>{flag(ops?.cod_checkout)}</dd></div>
    <div><dt>Thanh toán bằng ví</dt><dd>{flag(ops?.wallet_spending)}</dd></div>
    <div><dt>Quyết định tài chính ngoài COD</dt><dd>{flag(ops?.financial_decisions)}</dd></div>
    <div><dt>Điều phối tự động</dt><dd>{flag(ops?.automatic_dispatch)}</dd></div>
    <div><dt>Chính sách phê duyệt</dt><dd>{policy ? policy.single_admin===true?'Một Admin, có xác thực lại':policy.single_admin===false?'Phê duyệt độc lập':'Chưa xác định' : error || 'Đang tải…'}</dd></div>
  </dl>{error&&<p role="alert">{error}</p>}</div><section className="roleCard"><h3>Lịch sử và chứng từ</h3><p>Chọn nhóm hồ sơ để đối chiếu người xử lý, thời điểm, lý do và bằng chứng gốc.</p><div className="adminAuditLinks"><button type="button" className="secondary" onClick={()=>onNavigate('onboarding')}>Lịch sử duyệt hồ sơ</button><button type="button" className="secondary" onClick={()=>onNavigate('incidents')}>Sự cố và chứng từ giao hàng</button><button type="button" className="secondary" onClick={()=>onNavigate('sellerFinance')}>Hồ sơ và lịch sử tài chính</button></div></section></section>
}
