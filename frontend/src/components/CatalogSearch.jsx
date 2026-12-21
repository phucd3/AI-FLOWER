import { useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Camera, LoaderCircle, Search, X } from 'lucide-react'
import { api } from '../services/api'
import { createSuggestionController, suggestionQuery } from '../utils/catalogSuggestions'
import './catalog-search.css'

const labels = { product: 'Sản phẩm', shop: 'Cửa hàng', flower: 'Loại hoa', occasion: 'Dịp tặng', color: 'Màu sắc' }

export default function CatalogSearch({ value, onChange, onSubmit, label = 'Tìm kiếm sản phẩm',
  placeholder = 'Tìm hoa, cửa hàng, dịp tặng, ngân sách…', buttonLabel = 'Tìm kiếm',
  className = '', onClear, imageSearchTo, enabled = true }) {
  const id = useId()
  const input = useRef(null)
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [active, setActive] = useState(-1)
  const [result, setResult] = useState({ query: '', status: 'idle', items: [] })
  const query = suggestionQuery(value)
  useEffect(() => { setActive(-1) }, [query])
  useEffect(() => {
    const controller = createSuggestionController({ fetchSuggestions: api.catalogSuggestions, onState: setResult })
    controller.search(enabled && focused ? query : '')
    return controller.dispose
  }, [query, focused, enabled])
  const items = result.query === query ? result.items : []
  const expanded = enabled && focused && !dismissed && Boolean(query)
  const choose = item => {
    const next = item?.query || value
    setDismissed(true); setActive(-1)
    if (item) onChange(next)
    onSubmit(next, item)
  }
  const keyDown = event => {
    if (event.nativeEvent.isComposing || event.isComposing) return
    if (event.key === 'Escape' && expanded) {
      event.preventDefault(); event.stopPropagation(); setDismissed(true); setActive(-1)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault(); setDismissed(false)
      setActive(index => !items.length ? -1 : event.key === 'ArrowDown'
        ? (index + 1) % items.length : (index <= 0 ? items.length - 1 : index - 1))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      choose(expanded && active >= 0 ? items[active] : undefined)
    }
  }
  return <div className={`catalogSearch ${className}`} role="search" aria-label={label}
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) { setFocused(false); setActive(-1) } }}>
    <div className={`catalogSearchBar${focused ? ' isFocused' : ''}`}>
      <Search size={19} aria-hidden="true" />
      <input ref={input} type="search" role="combobox" aria-label={label} aria-autocomplete="list"
        aria-expanded={expanded} aria-controls={expanded ? `${id}-options` : undefined}
        aria-activedescendant={expanded && active >= 0 && items[active] ? `${id}-option-${active}` : undefined}
        aria-describedby={expanded ? `${id}-status` : undefined} autoComplete="off" maxLength={200}
        value={value} placeholder={placeholder}
        onFocus={() => { setFocused(true); setDismissed(false) }} onKeyDown={keyDown}
        onChange={event => { setActive(-1); setDismissed(false); onChange(event.target.value) }} />
      {Boolean(value) && <button type="button" className="catalogSearchIcon" aria-label="Xóa từ khóa"
        onClick={() => { onChange(''); setActive(-1); setDismissed(false); input.current?.focus(); onClear?.() }}><X size={17}/></button>}
      {imageSearchTo && <Link reloadDocument className="catalogSearchIcon catalogSearchCamera" aria-label="Tìm bằng hình ảnh" to={imageSearchTo}><Camera size={18} aria-hidden="true"/></Link>}
      <button type="button" className="catalogSearchSubmit" onClick={() => choose()}>{buttonLabel}</button>
    </div>
    {expanded && <div className="catalogSearchPanel">
      <p id={`${id}-status`} className="catalogSearchStatus" role="status" aria-live="polite">
        {result.query !== query || result.status === 'loading' ? <><LoaderCircle size={13} className="spin"/> Đang tìm trong danh mục…</>
          : result.status === 'error' ? 'Chưa tải được gợi ý. Bạn vẫn có thể nhấn Tìm kiếm.'
            : items.length ? `${items.length} gợi ý từ danh mục` : 'Không có gợi ý phù hợp. Thử từ khóa khác hoặc nhấn Tìm kiếm.'}
      </p>
      <ul id={`${id}-options`} role="listbox" aria-label="Gợi ý tìm kiếm">
        {items.map((item, index) => <li id={`${id}-option-${index}`} role="option"
          aria-selected={active === index} key={`${item.type}-${item.product_id || item.shop_id || item.label}-${index}`}
          className={active === index ? 'isActive' : ''} tabIndex={-1}
          onMouseDown={event => event.preventDefault()} onClick={() => choose(item)}
          onPointerMove={() => setActive(index)}>
          <Search size={14} aria-hidden="true"/><span>{item.label}</span><small>{labels[item.type]}</small>
        </li>)}
      </ul>
    </div>}
  </div>
}
