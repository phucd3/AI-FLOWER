import { useEffect, useState } from 'react'
import { FolderOpen, Pencil, Plus, RefreshCw } from 'lucide-react'
import { api } from '../services/api'
import '../admin-catalog.css'

const blank = { id: null, name: '', description: '' }

export default function AdminCatalogCategories() {
  const [rows, setRows] = useState([])
  const [revision, setRevision] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState(null)
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')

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

  function edit(category) {
    setNotice('')
    setFormError('')
    setDraft({ ...category, description: category.description ?? '' })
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
      setDraft(null)
      setRevision(value => value + 1)
      setNotice(`Đã lưu danh mục “${payload.name}”.`)
    } catch (failure) {
      setFormError(failure.message)
    } finally {
      setSaving(false)
    }
  }

  return <section className="admin-card catalog-admin" aria-labelledby="catalog-admin-title">
    <div className="admin-card-header catalog-admin-header">
      <div>
        <h3 id="catalog-admin-title" className="admin-card-title"><FolderOpen size={19} aria-hidden="true" /> Danh mục sản phẩm</h3>
        <p className="admin-card-sub">Người bán có thể chọn các danh mục này khi tạo hoặc sửa sản phẩm.</p>
      </div>
      <div className="catalog-admin-actions">
        <button type="button" className="admin-btn admin-btn-secondary" disabled={loading || saving} onClick={() => setRevision(value => value + 1)}><RefreshCw size={16} aria-hidden="true" /> Làm mới</button>
        <button type="button" className="admin-btn admin-btn-primary" disabled={saving || Boolean(draft)} onClick={() => edit(blank)}><Plus size={16} aria-hidden="true" /> Thêm danh mục</button>
      </div>
    </div>
    <div className="admin-card-body catalog-admin-body">
      {notice && <p className="formSuccess" role="status">{notice}</p>}
      {draft && <form className="catalog-admin-form" aria-busy={saving} onSubmit={save}>
        <h4>{draft.id == null ? 'Thêm danh mục' : 'Chỉnh sửa danh mục'}</h4>
        <label>Tên danh mục<input autoFocus required minLength={2} maxLength={100} value={draft.name} disabled={saving}
          onChange={event => setDraft(current => ({ ...current, name: event.target.value }))} /></label>
        <label>Mô tả (tùy chọn)<textarea rows={3} maxLength={1000} value={draft.description} disabled={saving}
          onChange={event => setDraft(current => ({ ...current, description: event.target.value }))} /></label>
        {formError && <p className="formError" role="alert">{formError}</p>}
        <div className="catalog-admin-actions">
          <button type="button" className="admin-btn admin-btn-secondary" disabled={saving} onClick={() => setDraft(null)}>Hủy</button>
          <button type="submit" className="admin-btn admin-btn-primary" disabled={saving || draft.name.trim().length < 2}>{saving ? 'Đang lưu…' : 'Lưu danh mục'}</button>
        </div>
      </form>}
      {loading ? <p role="status">Đang tải danh mục…</p>
        : error ? <p className="formError" role="alert">{error}</p>
        : rows.length === 0 ? <p>Chưa có danh mục sản phẩm.</p>
        : <ul className="catalog-admin-list" aria-label="Danh mục hiện có">{rows.map(category => <li key={category.id}>
          <div><strong>{category.name}</strong>{category.description && <p>{category.description}</p>}</div>
          <button type="button" className="admin-btn admin-btn-secondary" aria-label={`Sửa danh mục ${category.name}`}
            disabled={saving || Boolean(draft)} onClick={() => edit(category)}><Pencil size={15} aria-hidden="true" /> Sửa</button>
        </li>)}</ul>}
    </div>
  </section>
}
