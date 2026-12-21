import { useLayoutEffect, useRef } from 'react'
import { RotateCcw, RotateCw, Search } from 'lucide-react'
import { ORIGINAL_FRAME, renderSearchFrame } from '../utils/visualSearchImage'

const handles = [
  ['nw', 'góc trên trái'], ['ne', 'góc trên phải'],
  ['sw', 'góc dưới trái'], ['se', 'góc dưới phải'],
]
const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }
const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

function adjust(frame, handle, dx, dy, bounds) {
  if (handle === 'move') return {
    ...frame,
    x: clamp(frame.x + dx, 0, 1 - frame.width),
    y: clamp(frame.y + dy, 0, 1 - frame.height),
  }

  const right = frame.x + frame.width
  const bottom = frame.y + frame.height
  const minWidth = Math.min(frame.width, 64 / bounds.width)
  const minHeight = Math.min(frame.height, 64 / bounds.height)
  const x = handle.endsWith('w') ? clamp(frame.x + dx, 0, right - minWidth) : frame.x
  const y = handle.startsWith('n') ? clamp(frame.y + dy, 0, bottom - minHeight) : frame.y
  return {
    ...frame, x, y,
    width: clamp(right + (handle.endsWith('e') ? dx : 0), x + minWidth, 1) - x,
    height: clamp(bottom + (handle.startsWith('s') ? dy : 0), y + minHeight, 1) - y,
  }
}

export default function VisualSearchCrop({ bitmap, frame, onChange, onApply, onCancel, onSearch, searchDisabled }) {
  const stage = useRef(null)
  const canvas = useRef(null)
  const moveButton = useRef(null)
  const drag = useRef(null)
  const confirmTouch = useRef(null)
  const { x, y, width, height, rotation } = frame

  useLayoutEffect(() => {
    renderSearchFrame(canvas.current, bitmap, { ...ORIGINAL_FRAME, rotation }, 800)
  }, [bitmap, rotation])
  useLayoutEffect(() => {
    moveButton.current?.focus({ preventScroll: true })
  }, [])

  const startDrag = handle => event => {
    if (!event.isPrimary || event.button !== 0 || drag.current) return
    const bounds = stage.current.getBoundingClientRect()
    drag.current = { id: event.pointerId, handle, frame, bounds, x: event.clientX, y: event.clientY }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  const moveDrag = event => {
    const active = drag.current
    if (active?.id !== event.pointerId) return
    const { bounds } = active
    const dx = event.clientX - active.x
    const dy = event.clientY - active.y
    if (dx === 0 && dy === 0 && !active.moved) return
    active.moved = true
    const currentBounds = stage.current.getBoundingClientRect()
    if (Math.abs(bounds.width - currentBounds.width) > 1 || Math.abs(bounds.height - currentBounds.height) > 1) {
      drag.current = null
      return
    }
    onChange(adjust(active.frame, active.handle, dx / bounds.width, dy / bounds.height, bounds))
  }
  const finishDrag = event => {
    moveDrag(event)
    endDrag(event)
  }
  const endDrag = event => {
    if (drag.current?.id === event.pointerId) drag.current = null
  }
  const adjustByKey = handle => event => {
    const direction = arrows[event.key]
    if (!direction) return
    event.preventDefault()
    const step = event.shiftKey ? 0.05 : 0.01
    onChange(adjust(frame, handle, direction[0] * step, direction[1] * step, stage.current.getBoundingClientRect()))
  }
  const rotate = () => onChange({
    rotation: (rotation + 90) % 360, x: clamp(1 - y - height, 0, 1 - height), y: x, width: height, height: width,
  })

  const tapAction = action => ({
    onClick: event => {
      const input = event.nativeEvent
      if (event.detail === 0 || (input.pointerType !== 'touch' && !input.sourceCapabilities?.firesTouchEvents)) action()
    },
    onPointerDown: event => {
      if (event.isPrimary && event.pointerType === 'touch') {
        confirmTouch.current = { id: event.pointerId, x: event.clientX, y: event.clientY }
      }
    },
    onPointerCancel: () => { confirmTouch.current = null },
    onPointerUp: event => {
      const touch = confirmTouch.current
      confirmTouch.current = null
      if (touch?.id === event.pointerId &&
        Math.hypot(event.clientX - touch.x, event.clientY - touch.y) < 10 &&
        event.currentTarget.contains(document.elementFromPoint(event.clientX, event.clientY))) action()
    },
  })

  return <section id="visual-crop" className="vsCrop" aria-label="Chỉnh vùng ảnh"
    onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); onCancel() } }}>
    <div className="vsPhoto vsCropPhoto">
      <div ref={stage} className="vsCropStage" onPointerMove={moveDrag} onPointerUp={finishDrag}
        onPointerCancel={endDrag} onLostPointerCapture={endDrag}>
        <canvas className="vsPreview" ref={canvas} role="img" aria-label="Ảnh gốc để chỉnh vùng"/>
        <div className="vsCropSelection" style={{ left: x * 100 + '%', top: y * 100 + '%',
          width: width * 100 + '%', height: height * 100 + '%' }}>
          <button ref={moveButton} className="vsCropMove" type="button" aria-label="Di chuyển vùng ảnh"
            aria-describedby="visual-crop-hint" onPointerDown={startDrag('move')} onKeyDown={adjustByKey('move')}/>
          {handles.map(([handle, label]) => <button key={handle} className={'vsCropHandle vsCropHandle-' + handle}
            type="button" aria-label={'Kéo ' + label} aria-describedby="visual-crop-hint"
            onPointerDown={startDrag(handle)} onKeyDown={adjustByKey(handle)}/>)}
        </div>
      </div>
      <button type="button" className="vsPrimary vsImageSearch" disabled={searchDisabled} {...tapAction(onSearch)}>
        <Search size={17} aria-hidden="true"/> Tìm sản phẩm
      </button>
    </div>
    <p className="vsNote" id="visual-crop-hint">Kéo khung hoặc các góc để chọn vùng ảnh. Dùng phím mũi tên để chỉnh chính xác.</p>
    <div className="vsRow vsBetween">
      <div className="vsRow">
        <button type="button" onClick={rotate}><RotateCw size={17}/> Xoay 90°</button>
        <button type="button" onClick={() => onChange(ORIGINAL_FRAME)}><RotateCcw size={17}/> Khôi phục ảnh gốc</button>
      </div>
      <div className="vsRow">
        <button type="button" onClick={onCancel}>Hủy chỉnh</button>
        <button className="vsPrimary" type="button" {...tapAction(onApply)}>Dùng vùng ảnh này</button>
      </div>
    </div>
  </section>
}
