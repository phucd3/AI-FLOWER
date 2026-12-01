import { useEffect, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'

const sources = { SELLER: 'Nhà bán', PLATFORM: 'Nền tảng', CO_FUNDED: 'Đồng tài trợ' }
const bases = { CUSTOMER_GOODS: 'Tiền hàng khách thực trả', SELLER_GOODS_BEFORE_COMMISSION: 'Tiền hàng nhà bán trước hoa hồng' }
const rules = { RETAIN: 'Giữ nguyên ngân sách đã dùng', PRORATE_VERIFIED_LINES: 'Hoàn theo dòng hàng đã xác minh' }
const statuses = { DRAFT: 'Bản nháp', APPROVED: 'Đang áp dụng', RETIRED: 'Đã thay thế' }
const vnd = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' })

function Versions({ voucher }) {
  const [result, setResult] = useState(null)
  const [source, setSource] = useState(voucher.funded_by || 'SELLER')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let active = true
    api.voucherFundingVersions(voucher.id).then(data => { if (active) setResult(data) })
      .catch(e => { if (active) setError(e.message) })
    return () => { active = false }
  }, [voucher.id, revision])

  async function save(operation) {
    setBusy(true)
    setError('')
    try {
      await operation()
      setRevision(n => n + 1)
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }

  return <>
    <p>Ngân sách {voucher.code} · {vnd.format(voucher.budget_vnd)}</p>
    <form className="crmCampaignForm" onSubmit={event => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      const bps = source === 'CO_FUNDED' ? Math.round(Number(fields.get('percent')) * 100) : source === 'PLATFORM' ? 10000 : 0
      save(() => api.draftVoucherFunding(voucher.id, { funded_by: source, platform_bps: bps,
        commission_basis: fields.get('basis'), refund_budget: fields.get('rule') }))
    }}>
      <div className="crmPolicyInputs">
        <label>Nguồn tài trợ<select value={source} onChange={event => setSource(event.target.value)}>
          {Object.entries(sources).filter(([key]) => voucher.scope !== 'PLATFORM' || key === 'PLATFORM')
            .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        {source === 'CO_FUNDED' && <label>Tỷ lệ nền tảng (%)<input type="number" name="percent" min="0.01" max="99.99" step=".01" required /></label>}
        <label>Cơ sở tính hoa hồng<select name="basis">{Object.entries(bases).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>Khi hoàn hàng<select name="rule">{Object.entries(rules).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      </div>
      <button disabled={busy}>Lưu đề xuất tài trợ</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result?.drafts.map(row => <article key={row.id}>
      <strong>Phiên bản #{row.id} · {statuses[row.status]}</strong>
      <span>{sources[row.funded_by]} · Nền tảng {row.platform_bps / 100}% · {bases[row.commission_basis]}</span>
      <span>{rules[row.refund_budget]}</span>
      {row.status === 'DRAFT' && result.can_approve && <button type="button" disabled={busy}
        onClick={() => save(() => api.approveVoucherFunding(voucher.id, row.id, {
          title: `Duyệt ${voucher.code} · Phiên bản #${row.id} · Nền tảng ${row.platform_bps / 100}%`,
          recipient: `${bases[row.commission_basis]} · ${rules[row.refund_budget]}`, amount: voucher.budget_vnd,
        }))}>Duyệt tài trợ trên TEST</button>}
    </article>)}
  </>
}

export default function VoucherFunding() {
  const [open, setOpen] = useState(false)
  const [options, setOptions] = useState(null)
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    let active = true
    setError('')
    api.adminCRMCampaignVouchers().then(rows => { if (active) setOptions(rows.filter(row => row.budget_vnd > 0)) })
      .catch(e => { if (active) setError(e.message) })
    return () => { active = false }
  }, [open])
  if (!COMMERCIAL_LIVE) return null
  const voucher = options?.find(row => String(row.id) === selected)
  return <details className="crmPolicySettings" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Chính sách tài trợ voucher</summary>
    {open && <div className="crmCampaignForm">
      {error && <p role="alert">{error}</p>}
      <label>Voucher có ngân sách<select value={selected} onChange={event => setSelected(event.target.value)}>
        <option value="">{options?.length === 0 ? 'Chưa có voucher có ngân sách' : 'Chọn voucher'}</option>
        {options?.map(row => <option key={row.id} value={row.id}>{row.code} · {row.name}</option>)}
      </select></label>
      {voucher && <Versions key={voucher.id} voucher={voucher}/>}
    </div>}
  </details>
}
