import { useEffect, useRef, useState } from 'react'
import { Loader2, MapPin, Search } from 'lucide-react'
import { resolveSuggestion, searchAddressSuggestions } from '../data/locations'

/* Street-address input with live autocomplete.
   - Debounced + abortable so typing never races the geocoder.
   - Picking a suggestion returns clean {address,district,city,coords} via onPick,
     so the map can be pinned exactly where the user chose. */
export default function AddressField({
  label = 'Số nhà, tên đường',
  value,
  onChange,
  district,
  city,
  onPick,
  placeholder,
  hint,
  externalLookup = false,
}) {
  const [items, setItems] = useState([])
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const rootRef = useRef(null)
  const abortRef = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    const onDocumentClick = event => {
      if (rootRef.current && !rootRef.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDocumentClick)
    return () => document.removeEventListener('mousedown', onDocumentClick)
  }, [open])

  useEffect(() => {
    const street = (value || '').trim()
    if (street.length < 3 || !city) {
      setItems([])
      return undefined
    }
    const timer = window.setTimeout(async () => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      setLoading(true)
      try {
        const rows = await searchAddressSuggestions({ address: street, district, city }, { signal: controller.signal, localOnly: !externalLookup })
        setItems(rows)
        setOpen(true)
      } catch (error) {
        if (error?.name !== 'AbortError') setItems([])
      } finally {
        setLoading(false)
      }
    }, 420)
    return () => window.clearTimeout(timer)
  }, [value, district, city])

  const pick = async item => {
    setOpen(false)
    setItems([])
    const resolved = await resolveSuggestion(item, { localOnly: !externalLookup })
    onPick?.(resolved)
  }

  return <div className="fullField addressSuggestField">
    <span className="fieldLabel">{label}</span>
    <div className="addressInput" ref={rootRef}>
      <Search size={15} className="addressInputIcon" aria-hidden="true" />
      <input
        value={value || ''}
        onChange={event => { onChange(event.target.value); setOpen(true) }}
        onFocus={() => setOpen(true)}
        placeholder={placeholder}
        autoComplete="off"
      />
      {loading && <Loader2 size={15} className="addressInputSpin" aria-hidden="true" />}
      {open && items.length > 0 && <div className="addressSuggestions" role="listbox">
        {items.map(item => <button type="button" key={item.place_id} role="option" onClick={() => pick(item)}>
          <MapPin size={13} aria-hidden="true" />
          <span>{item.display_name}</span>
          <small>{item.source === 'osm' ? 'Bản đồ' : 'Theo khu vực'}</small>
        </button>)}
      </div>}
    </div>
    {hint && <small className="fieldHint">{hint}</small>}
  </div>
}
