/* Lightweight toast bus: push from anywhere (even outside React), rendered by <ToastHost/>. */
const listeners = new Set()
const queue = []
let sequence = 0

function emit(item) {
  if (listeners.size === 0) {
    queue.push(item)
    return item.id
  }
  listeners.forEach(listener => listener(item))
  return item.id
}

export function subscribeToasts(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/* Toasts pushed before <ToastHost/> mounts are replayed once it mounts. */
export function drainQueuedToasts() {
  const pending = queue.splice(0, queue.length)
  return pending
}

function push({ title, text = '', tone = 'info', duration = 3400 }) {
  return emit({ id: `toast-${++sequence}`, title, text, tone, duration, leaving: false })
}

export const toast = {
  success: (title, text) => push({ title, text, tone: 'success' }),
  error: (title, text) => push({ title, text, tone: 'error', duration: 4800 }),
  info: (title, text) => push({ title, text, tone: 'info' }),
  cart: (title, text) => push({ title, text, tone: 'cart', duration: 2600 }),
}
