import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Info, ShoppingBag, X } from 'lucide-react'
import { drainQueuedToasts, subscribeToasts } from '../utils/toast'

const ICONS = {
  success: <CheckCircle2 size={17} />,
  error: <AlertTriangle size={17} />,
  info: <Info size={17} />,
  cart: <ShoppingBag size={17} />,
}

export default function ToastHost() {
  const [items, setItems] = useState([])
  const timers = useRef(new Map())

  const dismiss = id => {
    const timer = timers.current.get(id)
    if (timer) {
      window.clearTimeout(timer)
      timers.current.delete(id)
    }
    setItems(current => current.map(item => (item.id === id ? { ...item, leaving: true } : item)))
    window.setTimeout(() => setItems(current => current.filter(item => item.id !== id)), 220)
  }

  useEffect(() => {
    const add = item => setItems(current => (current.some(existing => existing.id === item.id) ? current : [...current, item].slice(-4)))
    drainQueuedToasts().forEach(add)
    const unsubscribe = subscribeToasts(add)
    return () => {
      unsubscribe()
      timers.current.forEach(timer => window.clearTimeout(timer))
      timers.current.clear()
    }
  }, [])

  useEffect(() => {
    items.forEach(item => {
      if (item.leaving || timers.current.has(item.id)) return
      const timer = window.setTimeout(() => dismiss(item.id), item.duration || 3400)
      timers.current.set(item.id, timer)
    })
  }, [items])

  return <div className="toastHost" role="status" aria-live="polite">
    {items.map(item => <div key={item.id} className={`toastItem tone-${item.tone}${item.leaving ? ' isLeaving' : ''}`}>
      <span className="toastIcon" aria-hidden="true">{ICONS[item.tone] || ICONS.info}</span>
      <div className="toastBody">
        <b>{item.title}</b>
        {item.text && <small>{item.text}</small>}
      </div>
      <button type="button" className="toastClose" onClick={() => dismiss(item.id)} aria-label="Đóng thông báo"><X size={14} /></button>
      <span className="toastBar" style={{ animationDuration: `${item.duration || 3400}ms` }} aria-hidden="true" />
    </div>)}
  </div>
}
