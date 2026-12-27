import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import { voucherDateTime } from '../utils/vietnamTime'
import { fundingLabels, newVoucher, voucherError, voucherLabels, voucherPayload, voucherStatus } from '../utils/voucherForm'
import ShippingVoucherIssue from './ShippingVoucherIssue'
import './voucher-workspace.css'

const pageSize = 20
const currency = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 2 })
const money = value => currency.format(Number(value)) + ' đ'
const normalizeSearch = value => value.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '').replaceAll('đ', 'd').trim()
const searchText = (query, ...values) => normalizeSearch(values.join(' ')).includes(normalizeSearch(query))

function PageControls({ page, next, onChange, label }) {
  return <nav className="voucherPages" aria-label={label}>
    <button type="button" className="secondary" onClick={() => onChange(page - 1)} disabled={page === 1}>Trang trước</button>
    <span>Trang {page}</span>
    <button type="button" className="secondary" onClick={() => onChange(page + 1)} disabled={!next}>Trang sau</button>
  </nav>
}

function VoucherPublicationAction({ voucher }) {
  const [followers, setFollowers] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const publish = async () => {
    if (busy || done) return
    setBusy(true); setError('')
    try { await api.communityPublishVoucher(voucher.id, followers); setDone(true) }
    catch { setError('Chưa phát hành được voucher. Không thể đổi đối tượng của voucher đã phát hành.') }
    finally { setBusy(false) }
  }
  return <div className="voucherPublication">
    {voucher.scope === 'SHOP' && <label><input type="checkbox" checked={followers} disabled={busy || done} onChange={e => setFollowers(e.target.checked)}/>Chỉ dành cho người đang theo dõi Shop</label>}
    <button type="button" disabled={busy || done} onClick={publish}>{done ? 'Đã phát hành tại Săn voucher' : busy ? 'Đang phát hành…' : 'Phát hành tại Săn voucher'}</button>
    <small>Không tự duyệt ngân sách; điều kiện và lượt dùng vẫn được kiểm tra tại checkout.</small>
    {error && <p role="alert">{error}</p>}
  </div>
}

function VoucherActivation({ voucher, onChanged }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const busy = useRef(false)
  async function change() {
    if (busy.current) return
    busy.current = true
    setPending(true)
    setError('')
    try {
      const updated = await api.setAcademicVoucherActivation(voucher.id, !voucher.is_active)
      if (updated?.id !== voucher.id || updated.is_active === voucher.is_active) {
        throw new Error('Unexpected voucher activation state')
      }
      onChanged(updated)
    } catch (failure) {
      setError(failure.status === 422 ? 'Không thể bật voucher đã hết hạn.'
        : 'Chưa đổi được trạng thái voucher. Hãy làm mới danh sách và thử lại.')
    } finally {
      busy.current = false
      setPending(false)
    }
  }
  return <div>
    <button type="button" className="secondary" onClick={change} disabled={pending}
      aria-label={(voucher.is_active ? 'Tắt voucher ' : 'Bật voucher ') + voucher.code}>
      {pending ? 'Đang lưu…' : voucher.is_active ? 'Tắt voucher' : 'Bật voucher'}
    </button>
    {error && <p role="alert">{error}</p>}
  </div>
}

function VoucherList({ rows, shops, productNames, variantNames, communityEnabled, academicWritable, onActivationChanged }) {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const currentTime = Date.now()
  const filtered = rows.filter(row => searchText(search, row.code, row.name) && (!status || voucherStatus(row, currentTime) === status))
  const activePage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)))
  return <>
    <div className="voucherFields">
      <label>Tìm voucher<input type="search" value={search} onChange={event => { setPage(1); setSearch(event.target.value) }}/></label>
      <label>Trạng thái<select value={status} onChange={event => { setPage(1); setStatus(event.target.value) }}>
        <option value="">Tất cả</option>
        {['Đang hiệu lực', 'Chưa bắt đầu', 'Đã hết hạn', 'Đã hết lượt', 'Chưa hiệu lực'].map(value => <option key={value}>{value}</option>)}
      </select></label>
    </div>
    {filtered.length === 0 && <p>{rows.length === 0 ? 'Chưa có voucher trong phạm vi của bạn.' : 'Không tìm thấy voucher phù hợp.'}</p>}
    <ul className="voucherList">
      {filtered.slice((activePage - 1) * pageSize, activePage * pageSize).map(row => {
        const filterText = [
          ...(row.product_ids ?? []).map(id => productNames.get(id) ?? 'Sản phẩm #' + id),
          ...(row.variant_ids ?? []).map(id => variantNames.get(id) ?? 'Biến thể #' + id),
        ]
        return <li key={row.id} className="voucherEntry">
          <h4>{row.code} · {row.name}</h4>
          <dl>
            <div><dt>Trạng thái</dt><dd>{voucherStatus(row, currentTime)}</dd></div>
            <div><dt>Mức giảm</dt><dd>{row.discount_type === 'PERCENTAGE' ? currency.format(Number(row.discount_value)) + '%' : money(row.discount_value)}
              {row.max_discount != null && ' · Tối đa ' + money(row.max_discount)}</dd></div>
            <div><dt>Điều kiện</dt><dd>Tiền hàng tối thiểu {money(row.min_subtotal)} · {row.per_customer_limit} lượt mỗi khách</dd></div>
            <div><dt>Phạm vi</dt><dd>{row.scope === 'SHOP' ? shops.find(shop => shop.id === row.shop_id)?.name ?? 'Cửa hàng #' + row.shop_id : 'Toàn sàn'}</dd></div>
            <div><dt>Áp dụng</dt><dd>{filterText.length ? filterText.join(', ') : 'Mọi sản phẩm trong phạm vi'}
              {row.target_segment && ' · Phân khúc ' + row.target_segment}</dd></div>
            <div><dt>Thời hạn</dt><dd>{row.starts_at ? voucherDateTime(row.starts_at) : 'Ngay khi đủ điều kiện'} → {row.ends_at ? voucherDateTime(row.ends_at) : 'Không giới hạn'}</dd></div>
            <div><dt>Lượt dùng</dt><dd>{row.used_count}/{row.usage_limit ?? 'không giới hạn'}</dd></div>
            {row.funded_by && <div><dt>Ngân sách</dt><dd>{money(row.budget_vnd)} · {fundingLabels[row.funded_by] ?? row.funded_by}</dd></div>}
          </dl>
          {academicWritable && row.can_toggle_academic_activation === true &&
            <VoucherActivation voucher={row} onChanged={onActivationChanged}/>}
          {communityEnabled && <VoucherPublicationAction voucher={row}/>}
        </li>
      })}
    </ul>
    {filtered.length > pageSize && <PageControls page={activePage} next={activePage * pageSize < filtered.length} onChange={setPage} label="Trang voucher"/>}
  </>
}

function VoucherField({ name, draft, errors, onChange, ...props }) {
  const id = 'voucher-' + name
  return <label htmlFor={id}>{voucherLabels[name]}
    <input
      id={id}
      name={name}
      value={draft[name]}
      aria-invalid={Boolean(errors[name])}
      aria-describedby={errors[name] ? id + '-error' : undefined}
      onChange={event => onChange(name, event.target.value)}
      {...props}
    />
    {errors[name] && <span className="voucherError" id={id + '-error'}>{errors[name]}</span>}
  </label>
}

function CatalogPicker({ role, draft, sellerProducts, sellerCatalogReady, onSelect, errors }) {
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [rows, setRows] = useState(null)
  const [next, setNext] = useState(false)
  const [failure, setFailure] = useState('')
  const [version, setVersion] = useState(0)

  useEffect(() => {
    if (role !== 'ADMIN') return
    if (draft.scope === 'SHOP' && !draft.shop_id) return
    const controller = new AbortController()
    const params = new URLSearchParams({ page_size: '12', page: String(page) })
    if (search) params.set('q', search)
    if (draft.scope === 'SHOP') params.set('shop_id', draft.shop_id)
    setRows(null)
    setFailure('')
    api.catalogPage(params, controller.signal).then(result => {
      if (!Array.isArray(result.items)) throw new Error('Invalid catalog response')
      if (controller.signal.aborted) return
      setRows(result.items)
      setNext(result.hasMore)
    }).catch(error => {
      if (!controller.signal.aborted) setFailure(voucherError(error).form ?? 'Chưa lấy được danh mục.')
    })
    return () => controller.abort()
  }, [role, draft.scope, draft.shop_id, search, page, version])

  if (draft.scope === 'SHOP' && !draft.shop_id) return <p>Chọn cửa hàng để xem danh mục.</p>
  const sellerRows = role === 'SELLER' ? sellerProducts.filter(row =>
    row.shop_id === Number(draft.shop_id) && row.status === 'ACTIVE' &&
    searchText(search, row.name, row.id, ...(row.variants ?? []).flatMap(variant => [variant.name, variant.sku]))) : []
  const displayed = role === 'SELLER' ? sellerRows.slice((page - 1) * 12, page * 12) : rows
  const hasMore = role === 'SELLER' ? page * 12 < sellerRows.length : next
  const addFilter = () => {
    setPage(1)
    setSearch(query.trim())
  }
  return <fieldset className="voucherPicker">
    <legend>Sản phẩm và SKU áp dụng</legend>
    <p>Chọn sản phẩm để áp dụng cho các biến thể của sản phẩm đó. Chọn SKU để áp dụng riêng cho biến thể. Voucher áp dụng cho hàng thỏa một trong hai lựa chọn.</p>
    <div className="voucherToolbar">
      <label>Tìm sản phẩm{role === 'SELLER' ? ' hoặc SKU' : ''}
        <input type="search" value={query} maxLength={200} onChange={event => setQuery(event.target.value)} onKeyDown={event => {
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) { event.preventDefault(); addFilter() }
        }}/>
      </label>
      <button type="button" className="secondary" onClick={addFilter}>Tìm sản phẩm</button>
    </div>
    {errors.product_ids && <p className="voucherError" role="alert">{errors.product_ids}</p>}
    {errors.variant_ids && <p className="voucherError" role="alert">{errors.variant_ids}</p>}
    {role === 'SELLER' && !sellerCatalogReady ? <p>Danh mục cửa hàng chưa sẵn sàng.</p> :
      failure ? <p role="alert">{failure} <button type="button" className="secondary" onClick={() => setVersion(value => value + 1)}>Thử lại</button></p> :
        displayed == null ? <p role="status">Đang tải danh mục…</p> :
          displayed.length ? <ul className="voucherOptions">{displayed.map(product => <li key={product.id}>
            <label>
              <input type="checkbox" checked={draft.product_ids.includes(product.id)}
                onChange={() => onSelect('product_ids', product, product)} />
              Cả sản phẩm · {product.name} {product.shop_name ? '· ' + product.shop_name : ''}
            </label>
            {(product.variants ?? []).filter(variant => variant.is_active !== false).map(variant => <label key={variant.id} className="voucherVariant">
              <input type="checkbox" checked={draft.variant_ids.includes(variant.id)}
                onChange={() => onSelect('variant_ids', product, variant)} />
              SKU {variant.sku ?? '#' + variant.id} · {variant.name}
            </label>)}
          </li>)}</ul> : <p>Không có sản phẩm phù hợp.</p>}
    {(hasMore || page > 1) && <PageControls page={page} next={hasMore && displayed != null} onChange={setPage} label="Trang danh mục voucher"/>}
  </fieldset>
}

function CreateVoucherForm({ role, shops, sellerProducts, sellerCatalogReady, onCreated, onCancel, writable, academic }) {
  const [draft, setDraft] = useState(() => ({
    ...newVoucher(role, role === 'SELLER' ? shops[0] : null), ...(academic ? { funded_by: 'SELLER' } : {}),
  }))
  const [selected, setSelected] = useState({ product_ids: new Map(), variant_ids: new Map() })
  const [errors, setErrors] = useState({})
  const [saving, setSaving] = useState(false)
  const pending = useRef(false)
  const composing = useRef(false)
  const validationContext = { role, shops, academic, products: selected.product_ids, variants: selected.variant_ids }
  const submit = async event => {
    event.preventDefault()
    if (!writable || pending.current || composing.current) return
    const { body, errors: validation } = voucherPayload(draft, validationContext)
    setErrors(validation)
    if (Object.keys(validation).length) return
    pending.current = true
    setSaving(true)
    try {
      const row = await api.createVoucher(body)
      if (!row?.id || row.code !== body.code) throw new Error('Unexpected voucher response')
      onCreated(row, selected)
    } catch (error) {
      setErrors(voucherError(error))
    } finally {
      pending.current = false
      setSaving(false)
    }
  }
  const update = (name, value) => {
    const reset = ['scope', 'shop_id'].includes(name)
    setDraft(old => ({
      ...old,
      ...(reset ? { product_ids: [], variant_ids: [] } : {}),
      ...(name === 'scope' ? { shop_id: '', funded_by: '' } : {}),
      [name]: value,
    }))
    if (reset) setSelected({ product_ids: new Map(), variant_ids: new Map() })
    setErrors(old => {
      const next = { ...old }
      delete next.form
      delete next[name]
      if (reset) { delete next.product_ids; delete next.variant_ids }
      return next
    })
  }
  const select = (field, product, item) => {
    const map = new Map(selected[field])
    if (map.has(item.id)) map.delete(item.id)
    else if (map.size >= 100) {
      setErrors(old => ({ ...old, [field]: 'Chọn tối đa 100 mục cho một voucher.' }))
      return
    } else map.set(item.id, { shop_id: product.shop_id, name: field === 'variant_ids'
      ? product.name + ' · SKU ' + (item.sku ?? '#' + item.id) + ' · ' + item.name : product.name })
    setSelected(old => ({ ...old, [field]: map }))
    update(field, [...map.keys()])
  }
  const validateField = (key, value) => {
    if (composing.current) return
    const message = voucherPayload({ ...draft, [key]: value }, validationContext).errors[key]
    setErrors(old => {
      const next = { ...old }
      if (message) next[key] = message
      else delete next[key]
      return next
    })
  }
  const field = (key, props = {}) => <VoucherField key={key} name={key} draft={draft} errors={errors}
    onChange={update} onBlur={event => validateField(key, event.target.value)} {...props}/>
  const selectField = (key, options) => <label htmlFor={'voucher-' + key}>{voucherLabels[key]}
    <select id={'voucher-' + key} name={key} value={draft[key]} aria-invalid={Boolean(errors[key])}
      aria-describedby={errors[key] ? 'voucher-' + key + '-error' : undefined} onChange={event => update(key, event.target.value)}>{options}</select>
    {errors[key] && <span className="voucherError" id={'voucher-' + key + '-error'}>{errors[key]}</span>}
  </label>
  const selectedCount = draft.product_ids.length + draft.variant_ids.length
  return <form className="voucherForm" aria-label="Tạo voucher" onSubmit={submit} noValidate
    onCompositionStart={() => { composing.current = true }} onCompositionEnd={() => { composing.current = false }}>
    <fieldset disabled={saving || !writable}>
      <legend>Tạo voucher</legend>
      <div className="voucherFields">
        {field('code', { required: true, autoComplete: 'off', maxLength: 40 })}
        {field('name', { required: true, maxLength: 160 })}
        {selectField('discount_type', [<option key="PERCENTAGE" value="PERCENTAGE">Phần trăm</option>, <option key="FIXED" value="FIXED">Số tiền cố định</option>])}
        {field('discount_value', { required: true, inputMode: draft.discount_type === 'PERCENTAGE' ? 'decimal' : 'numeric', placeholder: draft.discount_type === 'PERCENTAGE' ? 'Ví dụ 10.25 (%)' : 'Ví dụ 10000 (đ)' })}
        {field('max_discount', { inputMode: 'numeric' })}
        {field('min_subtotal', { inputMode: 'numeric', placeholder: '0' })}
        {field('usage_limit', { inputMode: 'numeric' })}
        {field('per_customer_limit', { inputMode: 'numeric', required: true })}
        {field('starts_at', { type: 'text', placeholder: 'dd/MM/yyyy HH:mm', autoComplete: 'off' })}
        {field('ends_at', { type: 'text', placeholder: 'dd/MM/yyyy HH:mm', autoComplete: 'off' })}
        {role === 'ADMIN' && <label>Phạm vi
          <select value={draft.scope} onChange={event => update('scope', event.target.value)}>
            <option value="PLATFORM">Toàn sàn</option><option value="SHOP">Một cửa hàng</option>
          </select></label>}
        {draft.scope === 'SHOP' && selectField('shop_id', [
          <option key="none" value="">Chọn cửa hàng</option>,
          ...shops.map(shop => <option value={shop.id} key={shop.id}>{shop.name} · #{shop.id}</option>),
        ])}
        <label>Đối tượng áp dụng
          <select value={draft.selection} onChange={event => update('selection', event.target.value)}>
            <option value="ALL">Mọi sản phẩm trong phạm vi</option><option value="SELECTED">Sản phẩm hoặc SKU được chọn</option>
          </select>
        </label>
        {academic ? <p>Nguồn tài trợ học thuật: nhà bán</p> : selectField('funded_by', [
          <option key="none" value="">Không khai báo ngân sách riêng</option>,
          ...Object.entries(fundingLabels).filter(([source]) => draft.scope === 'PLATFORM'
            ? source === 'PLATFORM' : role === 'ADMIN' || source === 'SELLER').map(([source, label]) =>
            <option key={source} value={source}>{label}</option>),
        ])}
        {(draft.funded_by || draft.selection === 'SELECTED') && field('budget_vnd', { inputMode: 'numeric', required: true })}
      </div>
      {draft.selection === 'SELECTED' && <>
        <p>Chọn sản phẩm hoặc SKU cần nguồn tài trợ và ngân sách.</p>
        <CatalogPicker key={draft.scope + ':' + draft.shop_id} {...{ role, draft, sellerProducts, sellerCatalogReady, errors }} onSelect={select}/>
        {selectedCount > 0 && <ul className="voucherSelected" aria-label="Mục đã chọn">{Object.entries(selected).flatMap(([type, entries]) =>
          [...entries].map(([id, entry]) => <li key={type + id}>
            {entry.name} <button type="button" className="secondary" aria-label={'Bỏ ' + entry.name}
              onClick={() => select(type, entry, { id })}>Bỏ chọn</button>
          </li>))}</ul>}
      </>}
      {draft.funded_by && !academic && <label className="voucherCheckbox">
        <input type="checkbox" checked={draft.allow_partial_discount}
          onChange={event => update('allow_partial_discount', event.target.checked)}/>
        Cho phép giới hạn mức giảm theo giá trị thanh toán tối thiểu
      </label>}
      {['PLATFORM', 'CO_FUNDED'].includes(draft.funded_by) && <p>Voucher dùng ngân sách sàn cần duyệt tài trợ trong CRM trước khi áp dụng.</p>}
      <label className="voucherCheckbox"><input type="checkbox" checked={draft.is_active} onChange={event => update('is_active', event.target.checked)}/>
        {voucherLabels.is_active}</label>
      {(errors.form || Object.keys(errors).length > 0) && <p className="voucherError" role="alert">{errors.form || 'Kiểm tra các trường được đánh dấu.'}</p>}
      <div className="voucherToolbar">
        <button type="submit" className="primary" disabled={saving || !writable}>{saving ? 'Đang tạo…' : 'Lưu voucher'}</button>
        <button type="button" className="secondary" onClick={onCancel} disabled={saving}>Hủy</button>
      </div>
    </fieldset>
  </form>
}

export default function VoucherWorkspace({ role, sellerShop, sellerProducts = [], sellerCatalogReady = false }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const [rows, setRows] = useState(null)
  const [shops, setShops] = useState(null)
  const [failure, setFailure] = useState('')
  const [shopFailure, setShopFailure] = useState(false)
  const [version, setVersion] = useState(0)
  const [creating, setCreating] = useState(false)
  const [created, setCreated] = useState('')
  const [references, setReferences] = useState({ products: new Map(), variants: new Map() })
  const listRequest = useRef(null)
  const hasOperations = Object.hasOwn(storefrontMode ?? {}, 'operations')
  const academicWritable = role === 'SELLER' && storefrontModeStatus === 'ready'
    && storefrontMode?.demo_read_only === false && storefrontMode?.operations?.operational_guard === true
    && storefrontMode.operations.academic_seller_voucher_writes === true
  const writable = storefrontModeStatus === 'ready' && storefrontMode?.demo_read_only === false
    && (!hasOperations || storefrontMode.operations?.operational_guard === false || academicWritable)

  useEffect(() => {
    const controller = new AbortController()
    listRequest.current = controller
    setFailure('')
    api.listVouchers(controller.signal).then(result => {
      if (!Array.isArray(result)) throw new Error('Invalid voucher list')
      if (!controller.signal.aborted) setRows(result)
    }).catch(error => {
      if (!controller.signal.aborted) setFailure(error.status === 429 ? voucherError(error).form : 'Chưa tải được danh sách voucher.')
    })
    return () => controller.abort()
  }, [version])

  useEffect(() => {
    if (role !== 'ADMIN') return
    const controller = new AbortController()
    setShopFailure(false)
    api.adminGetShops(controller.signal).then(result => {
      if (!Array.isArray(result)) throw new Error('Invalid shop list')
      if (!controller.signal.aborted) setShops(result)
    }).catch(() => {
      if (!controller.signal.aborted) setShopFailure(true)
    })
    return () => controller.abort()
  }, [role, version])

  const ownedShops = useMemo(() => {
    if (role === 'ADMIN') return shops ?? []
    const result = new Map(sellerShop ? [[sellerShop.id, sellerShop]] : [])
    for (const row of sellerProducts) {
      if (!result.has(row.shop_id)) result.set(row.shop_id, { id: row.shop_id, name: row.shop_name ?? 'Cửa hàng #' + row.shop_id })
    }
    return [...result.values()]
  }, [role, shops, sellerShop, sellerProducts])
  const productNames = new Map(sellerProducts.map(product => [product.id, product.name]))
  const variantNames = new Map(sellerProducts.flatMap(product => (product.variants ?? []).map(variant =>
    [variant.id, product.name + ' · SKU ' + (variant.sku ?? '#' + variant.id) + ' · ' + variant.name])))
  for (const [id, entry] of references.products) productNames.set(id, entry.name)
  for (const [id, entry] of references.variants) variantNames.set(id, entry.name)
  const createdVoucher = (row, selected) => {
    listRequest.current?.abort()
    setRows(old => [row, ...(old ?? []).filter(record => record.id !== row.id)])
    setReferences(old => ({
      products: new Map([...old.products, ...selected.product_ids]),
      variants: new Map([...old.variants, ...selected.variant_ids]),
    }))
    setCreated('Đã tạo voucher ' + row.code + '.' + (row.is_active ? '' : ' Voucher hiện chưa hiệu lực.'))
    setCreating(false)
  }
  const activationChanged = (row) => {
    listRequest.current?.abort()
    setRows(old => (old ?? []).map(record => record.id === row.id ? row : record))
  }
  return <section className="roleCard voucherWorkspace" aria-labelledby="voucher-heading">
    <div className="voucherToolbar">
      <h3 id="voucher-heading">Mã ưu đãi</h3>
      <button type="button" className="secondary" disabled={creating} onClick={() => setVersion(value => value + 1)}>Làm mới danh sách voucher</button>
      {writable && !creating && rows && !failure && (role !== 'SELLER' || ownedShops.length > 0) &&
        <button type="button" className="primary" onClick={() => { setCreated(''); setCreating(true) }}>Tạo voucher</button>}
    </div>
    {!writable && <p>Chỉ tra cứu voucher. {storefrontModeStatus === 'ready'
      ? 'Môi trường hiện tại chưa mở tạo voucher.' : 'Chưa xác nhận được trạng thái vận hành.'}</p>}
    {writable && role === 'SELLER' && ownedShops.length === 0 && <p>Chưa có cửa hàng để tạo voucher.</p>}
    {writable && storefrontMode?.shipping_voucher_checkout_enabled === true &&
      (role === 'ADMIN' || ownedShops.length > 0) && <ShippingVoucherIssue role={role} shops={ownedShops}/>}
    {shopFailure && <p role="alert">Chưa tải được cửa hàng. Làm mới danh sách để thử lại.</p>}
    {created && <p role="status">{created}</p>}
    {creating && <CreateVoucherForm role={role} shops={ownedShops} sellerProducts={sellerProducts}
      sellerCatalogReady={sellerCatalogReady} writable={writable} academic={academicWritable}
      onCreated={createdVoucher} onCancel={() => setCreating(false)}/>}
    {failure && <p role="alert">{failure}{rows && ' Danh sách bên dưới là kết quả lần tải trước.'}</p>}
    {rows ? <VoucherList {...{ rows, productNames, variantNames, academicWritable }} shops={ownedShops}
      onActivationChanged={activationChanged} communityEnabled={writable && storefrontMode?.community_enabled === true}/>
      : !failure && <p role="status">Đang tải voucher…</p>}
  </section>
}
