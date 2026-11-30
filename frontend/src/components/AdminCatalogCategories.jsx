import { useEffect, useRef, useState } from 'react'
import { Check, FolderOpen, Pencil, Plus, RefreshCw, Search, X } from 'lucide-react'
import { api } from '../services/api'
import '../admin-catalog.css'
import '../admin-workflow.css'

const blank = { id: null, name: '', description: '' }
const normalize = value => (value || '').toLocaleLowerCase('vi').normalize('NFD')
  .replace(/\p{M}/gu, '').replace(/đ/g, 'd').trim()

export default function AdminCatalogCategories() {
  const [rows, setRows] = useState([])
  const [revision, setRevision] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState(null)
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const [query, setQuery] = useState('')
  const trigger = useRef(null)
  const addButton = useRef(null)
  const search = normalize(query)
  const filtered = rows.filter(row => normalize([row.name, row.description].filter(Boolean).join(' ')).includes(search))

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    api.adminCatalogCategories()
      .then(categories => { if (active) setRows(categories) })
      .catch(failure => { if (active) setError(failure.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [revision])

  function edit(category, button) {
    trigger.current = button
    setNotice('')
    setFormError('')
    setDraft({ ...category, description: category.description ?? '' })
  }

  function closeEditor(focus = trigger.current) {
    setDraft(null)
    window.requestAnimationFrame(() => {
      const target = focus?.isConnected ? focus : addButton.current
      target?.focus()
    })
  }

  async function save(event) {
    event.preventDefault()
    if (saving || draft.name.trim().length < 2) return
    setSaving(true)
    setFormError('')
    const payload = { name: draft.name.trim(), description: draft.description.trim() || null }
    try {
      if (draft.id == null) await api.createCatalogCategory(payload)
      else await api.updateCatalogCategory(draft.id, payload)
      setQuery('')
      closeEditor(addButton.current)
      setRevision(value => value + 1)
      setNotice(`Đã lưu danh mục “${payload.name}”.`)
    } catch (failure) {
      setFormError(failure.message)
    } finally {
      setSaving(false)
    }
  }

  return <section className="admin-card catalog-admin adminWorkflow" aria-labelledby="catalog-admin-title">
    <div className="admin-card-header catalog-admin-header">
      <div>
        <h3 id="catalog-admin-title" className="admin-card-title"><FolderOpen size={19} aria-hidden="true"/> Danh mục sản phẩm</h3>
        <p className="admin-card-sub">Người bán chọn các danh mục này khi đăng sản phẩm.</p>
      </div>
      <div className="workflowActions">
        <button type="button" className="secondary workflowButton" disabled={loading || saving}
          onClick={() => setRevision(value => value + 1)}><RefreshCw size={16} aria-hidden="true"/> Làm mới</button>
        <button ref={addButton} type="button" className="primary workflowButton" disabled={saving || Boolean(draft)}
          onClick={event => edit(blank, event.currentTarget)}><Plus size={16} aria-hidden="true"/> Thêm danh mục</button>
      </div>
    </div>
    <div className="admin-card-body catalog-admin-body">
      {notice && <p className="formSuccess" role="status">{notice}</p>}
      {draft && <form className="catalog-admin-form catalogEditor" aria-labelledby="catalog-editor-title"
        aria-busy={saving} onSubmit={save} onKeyDown={event => {
          if (event.key === 'Escape' && !saving) { event.preventDefault(); closeEditor() }
        }}>
        <div className="catalogEditorHead">
          <h4 id="catalog-editor-title">{draft.id == null ? 'Thêm danh mục' : 'Chỉnh sửa danh mục'}</h4>
          <button type="button" className="secondary workflowButton" aria-label="Đóng biểu mẫu"
            disabled={saving} onClick={() => closeEditor()}><X size={17} aria-hidden="true"/></button>
        </div>
        <label>Tên danh mục<input autoFocus required minLength={2} maxLength={100} value={draft.name}
          placeholder="Ví dụ: Hoa sinh nhật" disabled={saving}
          onChange={event => setDraft(current => ({ ...current, name: event.target.value }))}/></label>
        <label>Mô tả (tùy chọn)<textarea rows={3} maxLength={1000} value={draft.description}
          placeholder="Mô tả sản phẩm phù hợp với danh mục này" disabled={saving}
          onChange={event => setDraft(current => ({ ...current, description: event.target.value }))}/></label>
        {formError && <p className="formError" role="alert">{formError}</p>}
        <div className="workflowActions">
          <button type="button" className="secondary workflowButton" disabled={saving} onClick={() => closeEditor()}>Hủy</button>
          <button type="submit" className="primary workflowButton" disabled={saving || draft.name.trim().length < 2}>
            <Check size={16} aria-hidden="true"/>{saving ? 'Đang lưu…' : 'Lưu danh mục'}
          </button>
        </div>
      </form>}
      {error && <p className="formError" role="alert">{error}</p>}
      {loading && <p role="status">Đang tải danh mục…</p>}
      {rows.length > 0 && <div className="catalogListToolbar">
        <label className="catalogSearch"><Search size={17} aria-hidden="true"/>
          <input type="search" aria-label="Tìm danh mục" placeholder="Tìm danh mục" value={query}
            onChange={event => setQuery(event.target.value)}/>
        </label>
        <small role="status">{search ? filtered.length + ' / ' + rows.length : rows.length} danh mục</small>
      </div>}
      {!loading && !error && filtered.length === 0
        ? <p className="workflowEmpty">{search ? 'Không tìm thấy danh mục phù hợp.' : 'Chưa có danh mục sản phẩm.'}</p>
        : filtered.length > 0 && <ul className="catalog-admin-list catalogList" aria-label="Danh mục hiện có">
          {filtered.map(category => <li key={category.id}>
            <div className="catalogListName">
              <span className="catalogFolder"><FolderOpen size={18} aria-hidden="true"/></span>
              <div><strong>{category.name}</strong>{category.description && <p>{category.description}</p>}</div>
            </div>
            <button type="button" className="secondary workflowButton" aria-label={'Sửa danh mục ' + category.name}
              disabled={saving || Boolean(draft)} onClick={event => edit(category, event.currentTarget)}>
              <Pencil size={15} aria-hidden="true"/> Sửa
            </button>
          </li>)}
        </ul>}
    </div>
  </section>
}
