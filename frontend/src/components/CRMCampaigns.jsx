import { useEffect, useState } from 'react'
import { api } from '../services/api'
import './crm-policy-settings.css'

const scopeNames = { PLATFORM: 'Toàn sàn', SHOP: 'Cửa hàng' }
const fundingNames = { PLATFORM: 'Sàn', SELLER: 'Cửa hàng', SHARED: 'Cùng tài trợ' }
const statusNames = { DRAFT: 'Bản nháp', APPROVED: 'Đã duyệt', PAUSED: 'Đã tạm dừng', CANCELLED: 'Đã hủy' }
const segments = {
  ALL: 'Tất cả khách đủ điều kiện', NEW: 'Khách mới', RETURNING: 'Mua lại',
  LOYAL: 'Thân thiết', VIP: 'VIP', AT_RISK: 'Nguy cơ rời bỏ', INACTIVE: 'Không hoạt động', POTENTIAL: 'Tiềm năng'
}
const initial = { name: '', scope: 'PLATFORM', shop_id: '', voucher_id: '', target_segment: 'ALL', budget_vnd: '0', funded_by: 'PLATFORM' }
const currency = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 2 })
const vnd = value => value == null ? 'Chưa xác định' : currency.format(Number(value))

export default function CRMCampaigns() {
  const [opened, setOpened] = useState(false)
  const [draft, setDraft] = useState(initial)
  const [campaigns, setCampaigns] = useState([])
  const [shops, setShops] = useState([])
  const [vouchers, setVouchers] = useState([])
  const [details, setDetails] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function refresh() {
    const result = await api.adminCRMCampaigns()
    setCampaigns(result.campaigns)
  }

  useEffect(() => {
    if (!opened) return
    setError('')
    setBusy(true)
    Promise.all([refresh(), api.adminGetShops(), api.adminCRMCampaignVouchers()])
      .then(([, shopRows, voucherRows]) => { setShops(shopRows); setVouchers(voucherRows) })
      .catch(() => setError('Không tải được dữ liệu chiến dịch.'))
      .finally(() => setBusy(false))
  }, [opened])

  function change(key, value) {
    setDraft(previous => {
      if (key === 'scope') return { ...previous, scope: value, shop_id: '', voucher_id: '', funded_by: 'PLATFORM' }
      if (key === 'shop_id') return { ...previous, shop_id: value, voucher_id: '' }
      return { ...previous, [key]: value }
    })
  }

  async function run(operation) {
    setBusy(true)
    setError('')
    try {
      await operation()
    } catch (failure) {
      setError(failure.message || 'Không cập nhật được chiến dịch.')
    } finally {
      setBusy(false)
    }
  }

  function create(event) {
    event.preventDefault()
    run(async () => {
      await api.adminCRMCampaignDraft({
        ...draft, name: draft.name.trim(), shop_id: draft.shop_id ? Number(draft.shop_id) : null,
        voucher_id: draft.voucher_id ? Number(draft.voucher_id) : null
      })
      setDraft(initial)
      setDetails(null)
      await refresh()
    })
  }

  function action(campaign, verb) {
    const changesState = verb === 'approve' || verb === 'pause'
    if (verb === 'approve' && !window.confirm('Xác nhận duyệt cấu hình chiến dịch này?')) return
    run(async () => {
      const result = await api.adminCRMCampaignAction(campaign.id, verb, changesState ? 'POST' : 'GET')
      if (changesState) {
        setDetails(null)
        await refresh()
      } else {
        setDetails({ id: campaign.id, verb, result })
      }
    })
  }

  const matchingVouchers = vouchers.filter(row => row.scope === draft.scope && (row.shop_id ?? '') === (Number(draft.shop_id) || ''))
  return <details className="crmPolicySettings" onToggle={event => setOpened(event.currentTarget.open)}>
    <summary>Chiến dịch chăm sóc khách hàng</summary>
    {error && <p role="alert">{error}</p>}
    {opened && <>
      <form onSubmit={create} className="crmCampaignForm">
        <div className="crmPolicyInputs">
          <label>Tên chiến dịch<input required minLength={2} maxLength={160} value={draft.name} onChange={event => change('name', event.target.value)}/></label>
          <label>Phạm vi<select value={draft.scope} onChange={event => change('scope', event.target.value)}>
            {Object.entries(scopeNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          {draft.scope === 'SHOP' && <label>Cửa hàng<select required value={draft.shop_id} onChange={event => change('shop_id', event.target.value)}>
            <option value="">Chọn cửa hàng</option>{shops.map(shop => <option key={shop.id} value={shop.id}>{shop.name}</option>)}
          </select></label>}
          <label>Nhóm khách<select value={draft.target_segment} onChange={event => change('target_segment', event.target.value)}>
            {Object.entries(segments).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>Ngân sách dự kiến (VND)<input required type="number" min="0" max="1000000000" step="0.01" value={draft.budget_vnd} onChange={event => change('budget_vnd', event.target.value)}/></label>
          <label>Nguồn tài trợ<select value={draft.funded_by} onChange={event => change('funded_by', event.target.value)}>
            {Object.entries(fundingNames).filter(([value]) => draft.scope === 'SHOP' || value === 'PLATFORM')
              .map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>Voucher liên kết<select value={draft.voucher_id} onChange={event => change('voucher_id', event.target.value)}>
            <option value="">Chưa liên kết</option>{matchingVouchers.map(row => <option key={row.id} value={row.id}>{row.code} · {row.name}</option>)}
          </select></label>
        </div>
        <button disabled={busy}>Lưu nháp chiến dịch</button>
      </form>
      {campaigns.map(row => <article key={row.id}>
        <h4>{row.name} · {statusNames[row.status]}</h4>
        <p>{row.shop_id ? shops.find(shop => shop.id === row.shop_id)?.name || 'Cửa hàng #' + row.shop_id : scopeNames.PLATFORM} · {segments[row.target_segment]} · {vnd(row.budget_vnd)}</p>
        <div className="crmCampaignActions">
          {row.status === 'DRAFT' && <>
            <button type="button" disabled={busy} onClick={() => action(row, 'preview')}>Xem trước đối tượng</button>
            <button type="button" disabled={busy || details?.id !== row.id || details?.verb !== 'preview'} onClick={() => action(row, 'approve')}>Duyệt cấu hình</button>
          </>}
          {row.status === 'APPROVED' && <button type="button" disabled={busy} onClick={() => action(row, 'pause')}>Tạm dừng</button>}
          {row.status !== 'DRAFT' && <button type="button" disabled={busy} onClick={() => action(row, 'report')}>Xem báo cáo</button>}
        </div>
        {details?.id === row.id && <aside className="crmPolicyPreview" aria-live="polite">
          {details.verb === 'preview' ? <>
            <strong>{details.result.audience_count} khách trong nhóm</strong>
            <span>Đồng ý nhận marketing · Email {details.result.consented_by_channel.EMAIL} · SMS {details.result.consented_by_channel.SMS} · Thông báo {details.result.consented_by_channel.PUSH}</span>
          </> : <>
            <span>Lượt voucher đủ điều kiện · {details.result.redemptions ?? 'Chưa xác định'}</span>
            <span>Tiền hàng tại checkout · {vnd(details.result.goods_at_checkout_vnd)}</span>
            <span>Giảm giá ghi nhận tại checkout · {vnd(details.result.discount_cost_vnd)}</span>
            <span>Doanh thu ròng lịch sử · {vnd(details.result.historical_net_revenue_vnd)}</span>
            <small>{details.result.note}</small>
          </>}
        </aside>}
      </article>)}
    </>}
  </details>
}
