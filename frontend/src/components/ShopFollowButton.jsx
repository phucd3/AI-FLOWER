import { useEffect, useRef, useState } from 'react'
import { Heart } from 'lucide-react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import './community-center.css'

export default function ShopFollowButton({ shopId, enabled = false }) {
  const { user } = useStore()
  const generation = useRef(0)
  const [reload, setReload] = useState(0)
  const [following, setFollowing] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    generation.current += 1
    setFollowing(null); setError(''); setBusy(false)
    if (!enabled || user?.role !== 'CUSTOMER') return
    const controller = new AbortController()
    api.communityFollowState(shopId, controller.signal).then(row => {
      if (!controller.signal.aborted) setFollowing(row.following)
    }).catch(() => { if (!controller.signal.aborted) setError('Chưa tải được trạng thái theo dõi.') })
    return () => { generation.current += 1; controller.abort() }
  }, [enabled, shopId, user?.id, user?.role, reload])
  if (!enabled || user?.role !== 'CUSTOMER') return null
  const toggle = async () => {
    if (busy || following == null) return
    const current = generation.current
    setBusy(true); setError('')
    try {
      const row = await (following ? api.communityUnfollow(shopId) : api.communityFollow(shopId))
      if (generation.current === current) setFollowing(row.following)
    } catch { if (generation.current === current) setError('Chưa cập nhật được theo dõi. Vui lòng thử lại.') }
    finally { if (generation.current === current) setBusy(false) }
  }
  return <div className="community-follow">
    <button type="button" className="secondary" aria-pressed={following === true}
      disabled={busy || following == null} onClick={toggle}>
      <Heart size={15} fill={following ? 'currentColor' : 'none'}/>{busy ? 'Đang cập nhật…' : following ? 'Đang theo dõi' : 'Theo dõi Shop'}
    </button>
    {error && <div role="alert"><p>{error}</p><button type="button" onClick={() => setReload(v => v + 1)}>Thử lại trạng thái theo dõi</button></div>}
  </div>
}
