import { useEffect, useRef, useState } from 'react'
import { Camera, Repeat2, X, Zap } from 'lucide-react'
import { canvasPhoto } from '../utils/visualSearchImage'

const stopTracks = stream => stream?.getTracks().forEach(track => track.stop())

export default function VisualSearchCamera({ onPhoto, onFile, onNativeCapture, onClose }) {
  const video = useRef(null)
  const stream = useRef(null)
  const request = useRef(0)
  const [status, setStatus] = useState('ready')
  const [facing, setFacing] = useState('environment')
  const [cameraCount, setCameraCount] = useState(0)
  const [torch, setTorch] = useState(null)
  const [message, setMessage] = useState('')
  const [capturing, setCapturing] = useState(false)

  const stop = () => {
    request.current += 1
    stopTracks(stream.current)
    stream.current = null
    if (video.current) video.current.srcObject = null
  }

  const pause = () => {
    stop()
    setStatus('ready')
    setCapturing(false)
  }

  useEffect(() => {
    window.addEventListener('pagehide', pause)
    return () => { window.removeEventListener('pagehide', pause); stop() }
  }, [])

  async function start(mode) {
    stop()
    const id = request.current
    setStatus('starting')
    setTorch(null)
    setMessage('')
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new DOMException('', 'NotSupportedError')
      const opened = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: mode }, width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false,
      })
      if (id !== request.current) { stopTracks(opened); return }
      stream.current = opened
      video.current.srcObject = opened
      const [track] = opened.getVideoTracks()
      setFacing(track.getSettings?.().facingMode || mode)
      setTorch(track.getCapabilities?.().torch === true ? false : null)
      setStatus('active')
      track.addEventListener('ended', () => {
        if (id !== request.current) return
        stop()
        setStatus('error')
        setMessage('Camera đã ngắt kết nối. Bạn có thể chọn ảnh.')
      }, { once: true })
      try {
        const devices = await navigator.mediaDevices.enumerateDevices()
        if (id === request.current) setCameraCount(devices.filter(device => device.kind === 'videoinput').length)
      } catch { /* Camera preview is still usable. */ }
    } catch (error) {
      if (id !== request.current) return
      stop()
      setStatus('error')
      setMessage(error.name === 'NotAllowedError' || error.name === 'SecurityError'
        ? 'Trình duyệt chưa cho phép dùng camera. Hãy chọn ảnh từ thiết bị.'
        : 'Không mở được camera. Hãy chọn ảnh từ thiết bị.')
    }
  }

  async function toggleTorch() {
    const id = request.current
    const track = stream.current?.getVideoTracks()[0]
    try {
      await track.applyConstraints({ advanced: [{ torch: !torch }] })
      if (id === request.current) setTorch(!torch)
    } catch {
      if (id === request.current) setMessage('Thiết bị không bật được đèn camera.')
    }
  }

  async function capture() {
    const id = request.current
    const source = video.current
    if (capturing || !source?.videoWidth || !source.videoHeight) return
    setCapturing(true)
    const canvas = document.createElement('canvas')
    try {
      const scale = Math.min(1, 1600 / Math.max(source.videoWidth, source.videoHeight))
      canvas.width = Math.round(source.videoWidth * scale)
      canvas.height = Math.round(source.videoHeight * scale)
      canvas.getContext('2d').drawImage(source, 0, 0, canvas.width, canvas.height)
      const photo = await canvasPhoto(canvas, 'image/jpeg')
      if (id !== request.current) return
      stop()
      onPhoto(photo)
    } catch {
      if (id === request.current) setMessage('Chưa chụp được ảnh. Hãy thử lại.')
    } finally {
      canvas.width = canvas.height = 1
      if (id === request.current) setCapturing(false)
    }
  }

  return <section className="vsCamera" aria-label="Chụp ảnh">
    <div className="vsRow vsBetween"><h2>Camera</h2>
      <button type="button" onClick={() => { stop(); onClose() }}><X size={17}/> Đóng camera</button>
    </div>
    <video ref={video} className={status === 'active' ? 'vsVideo' : 'vsVideo vsHidden'} autoPlay muted playsInline aria-label="Xem trước từ camera"/>
    {message && <p role="status">{message}</p>}
    {status === 'starting' && <p role="status">Đang chờ quyền camera…</p>}
    <div className="vsRow">
      {status === 'active' ? <>
        <button type="button" className="vsPrimary" onClick={capture} disabled={capturing}><Camera size={17}/> Chụp ảnh</button>
        {cameraCount > 1 && <button type="button" disabled={capturing} onClick={() => start(facing === 'environment' ? 'user' : 'environment')}><Repeat2 size={17}/> Đổi camera</button>}
        {torch !== null && <button type="button" onClick={toggleTorch} aria-pressed={torch}><Zap size={17}/> Đèn camera</button>}
      </> : status === 'ready' && <button type="button" className="vsPrimary" onClick={() => start('environment')}><Camera size={17}/> Cho phép camera</button>}
      {status !== 'active' && <button type="button" onClick={() => { pause(); onNativeCapture() }}>Dùng camera của thiết bị</button>}
      <button type="button" onClick={() => { pause(); onFile() }}>Chọn ảnh</button>
    </div>
  </section>
}
