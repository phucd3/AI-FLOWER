import { useEffect, useRef, useState } from 'react'

const hoverCapable = () => typeof window !== 'undefined' && Boolean(window.matchMedia?.('(hover: hover) and (pointer: fine)').matches)

/* Shared dropdown behaviour: hover opens on desktop, click pins, click-outside/Escape closes.
   Fixes the old "hover + click toggle fight" bug where clicking a hovered trigger closed it. */
export function useDropdown() {
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)

  const close = (returnFocus = false) => {
    setOpen(false)
    setPinned(false)
    if (returnFocus) triggerRef.current?.focus()
  }

  const toggle = () => {
    if (!open) {
      setOpen(true)
      setPinned(true)
      return
    }
    if (!pinned) {
      setPinned(true)
      return
    }
    close()
  }

  useEffect(() => {
    if (!open) return undefined
    const onPointerDown = event => { if (!rootRef.current?.contains(event.target)) close() }
    const onKeyDown = event => { if (event.key === 'Escape') close(true) }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  const hoverProps = {
    onPointerEnter: () => { if (hoverCapable()) setOpen(true) },
    onPointerLeave: () => { if (hoverCapable() && !pinned) setOpen(false) },
  }

  return { rootRef, triggerRef, open, pinned, close, toggle, hoverProps }
}
