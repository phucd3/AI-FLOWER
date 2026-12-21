import { useEffect, useRef, useState } from 'react'
import { Camera, Repeat2, X, Zap } from 'lucide-react'
import { canvasPhoto } from '../utils/visualSearchImage'

const stopTracks = stream => stream?.getTracks().forEach(track => track.stop())

export default function VisualSearchCamera({ onPhoto, onFile, onNativeCapture, onClose }) {
  const isMobile = navigator.userAgentData?.mobile === true
    || /Android|iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  const video = useRef(null)
  const stream = useRef(null)
  const request = useRef(0)
  const activeDevice = useRef('')
  const [status, setStatus] = useState('ready')
  const [devices, setDevices] = useState([])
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
    setMessage('')
  }

  useEffect(() => {
    window.addEventListener('pagehide', pause)
    return () => { window.removeEventListener('pagehide', pause); stop() }
  }, [])

  async function start(deviceId) {
    stop()
    const id = request.current
    setStatus('starting')
    setTorch(null)
    setMessage('')
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new DOMException('', 'NotSupportedError')
      const camera = deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: 'environment' } }
      const opened = await navigator.mediaDevices.getUserMedia({
        video: { ...camera, width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false,
      })
      if (id !== request.current) { stopTracks(opened); return }
      stream.current = opened
      video.current.srcObject = opened
      const [track] = opened.getVideoTracks()
      activeDevice.current = track.getSettings?.().deviceId || deviceId || ''
      setTorch(track.getCapabilities?.().torch === true ? false : null)
      setStatus('active')
      track.addEventListener('ended', () => {
        if (id !== request.current) return
        stop()
        setStatus('error')
        setMessage('Camera đã ngắt kết nối. Bạn có thể chọn ảnh.')
      }, { once: true })
      try {
        const available = await navigator.mediaDevices.enumerateDevices()
        if (id === request.current) setDevices([...new Set(available.filter(device =>
          device.kind === 'videoinput' && device.deviceId).map(device => device.deviceId))])
      } catch { /* Camera preview is still usable. */ }
    } catch (error) {
      if (id !== request.current) return
      stop()
      const permissionDenied = error.name === 'NotAllowedError' || error.name === 'SecurityError'
      setStatus(permissionDenied ? 'permission-denied' : 'error')
      setMessage(permissionDenied
        ? 'Trình duyệt chưa cho phép dùng camera. Hãy chọn ảnh từ thiết bị.'
        : 'Không mở được camera. Hãy chọn ảnh từ thiết bị.')
    }
  }

  function switchCamera() {
    if (devices.length < 2) return
    const next = (devices.indexOf(activeDevice.current) + 1) % devices.length
    start(devices[next])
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
    {status === 'permission-denied' && !isMobile && <p>Mở quyền Camera cho trang này trong cài đặt trình duyệt, rồi thử mở lại camera.</p>}
    {status === 'starting' && <p role="status">Đang chờ quyền camera…</p>}
    <div className="vsRow">
      {status === 'active' ? <>
        <button type="button" className="vsPrimary" onClick={capture} disabled={capturing}><Camera size={17}/> Chụp ảnh</button>
        {devices.length > 1 && <button type="button" disabled={capturing} onClick={switchCamera}><Repeat2 size={17}/> Đổi camera</button>}
        {torch !== null && <button type="button" onClick={toggleTorch} aria-pressed={torch}><Zap size={17}/> Đèn camera</button>}
      </> : status !== 'starting' && <button type="button" className="vsPrimary" onClick={() => start()}><Camera size={17}/> {status === 'ready' ? 'Cho phép camera' : 'Thử mở lại camera'}</button>}
      {isMobile && status !== 'active' && status !== 'starting' &&
        <button type="button" onClick={() => { pause(); onNativeCapture() }}>Chụp bằng camera điện thoại</button>}
      <button type="button" onClick={() => { pause(); onFile() }}>Chọn ảnh</button>
    </div>
  </section>
}
