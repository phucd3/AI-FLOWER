import { useEffect, useRef, useState } from 'react'
import { divIcon, map, marker, tileLayer } from 'leaflet'
import 'leaflet/dist/leaflet.css'

const pinIcon = divIcon({ className: 'commercialLocationMarker', iconSize: [28, 28], iconAnchor: [14, 28] })
const OSM_TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const configuredTileUrl = import.meta.env.VITE_COMMERCIAL_MAP_TILE_URL?.trim()
const configuredAttribution = import.meta.env.VITE_COMMERCIAL_MAP_ATTRIBUTION?.trim()
const hasConfiguredTileSource = configuredTileUrl?.startsWith('https://') && configuredTileUrl.includes('{z}') &&
  configuredTileUrl.includes('{x}') && configuredTileUrl.includes('{y}')
const tileUrl = hasConfiguredTileSource && configuredAttribution ? configuredTileUrl : OSM_TILE_URL
const tileAttribution = tileUrl === OSM_TILE_URL
  ? '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a> · <a href="https://www.openstreetmap.org/fixthemap" target="_blank" rel="noreferrer">Báo lỗi bản đồ</a>'
  : configuredAttribution

export default function CommercialPinMap({ pin, center, zoom, disabled, onPin }) {
  const container = useRef(null)
  const view = useRef(null)
  const markerRef = useRef(null)
  const selectPoint = useRef(null)
  const layerRef = useRef(null)
  const [retry, setRetry] = useState(0)
  const [mapState, setMapState] = useState('loading')
  const [tileErrorCount, setTileErrorCount] = useState(0)
  const initialView = useRef({ center: pin || center, zoom: pin ? 17 : zoom })
  const [latitude, longitude] = pin || []
  selectPoint.current = point => {
    if (disabled) return
    const wrapped = point.wrap()
    onPin({ latitude: Number(wrapped.lat.toFixed(7)), longitude: Number(wrapped.lng.toFixed(7)) })
  }

  useEffect(() => {
    const instance = map(container.current).setView(initialView.current.center, initialView.current.zoom)
    view.current = instance
    instance.on('click', event => selectPoint.current(event.latlng))
    const resize = () => requestAnimationFrame(() => {
      if (view.current === instance && container.current?.isConnected) instance.invalidateSize({ pan: false, debounceMoveend: true })
    })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
    observer?.observe(container.current)
    window.addEventListener('resize', resize, { passive: true })
    const frame = requestAnimationFrame(resize)
    instance.whenReady(resize)
    return () => {
      cancelAnimationFrame(frame)
      observer?.disconnect()
      window.removeEventListener('resize', resize)
      instance.remove(); view.current = null; markerRef.current = null; layerRef.current = null
    }
  }, [])

  useEffect(() => {
    const instance = view.current
    if (!instance) return undefined
    let completed = false
    let failures = 0
    setMapState('loading')
    setTileErrorCount(0)
    const layer = tileLayer(tileUrl, { maxZoom: 19, attribution: tileAttribution, updateWhenIdle: true,
      keepBuffer: 1, crossOrigin: false })
    layer.on('loading', () => { if (!completed) setMapState('loading') })
    layer.on('tileerror', () => {
      failures += 1
      setTileErrorCount(failures)
      setMapState('error')
    })
    layer.on('load', () => {
      completed = true
      setMapState(failures ? 'error' : 'ready')
    })
    layerRef.current = layer
    layer.addTo(instance)
    const timeout = window.setTimeout(() => {
      if (!completed) setMapState('error')
    }, 12000)
    instance.invalidateSize({ pan: false })
    return () => { window.clearTimeout(timeout); layer.off(); layer.remove(); layerRef.current = null }
  }, [retry])

  useEffect(() => {
    const instance = view.current
    if (latitude == null || longitude == null) {
      markerRef.current?.remove()
      markerRef.current = null
      return
    }
    const position = [latitude, longitude]
    if (!markerRef.current) {
      markerRef.current = marker(position, { icon: pinIcon, draggable: true, title: 'Vị trí đã ghim' }).addTo(instance)
      markerRef.current.on('dragend', event => selectPoint.current(event.target.getLatLng()))
    } else {
      markerRef.current.setLatLng(position)
    }
    if (disabled) markerRef.current.dragging.disable()
    else markerRef.current.dragging.enable()
    if (instance.getZoom() < 15 || !instance.getBounds().pad(-0.18).contains(position)) {
      instance.setView(position, Math.max(17, instance.getZoom()))
    }
  }, [latitude, longitude, disabled])

  return <div className="commercialLocationMapWrap">
    <div className="commercialLocationMapFrame">
      <div ref={container} className="commercialLocationMap" role="region" aria-label="Bản đồ chọn vị trí" aria-busy={mapState === 'loading'}/>
      {mapState !== 'ready' && <div className={`commercialMapMessage ${mapState === 'error' ? 'isError' : ''}`} role={mapState === 'error' ? 'alert' : 'status'}>
        {mapState === 'loading' ? 'Đang tải lớp bản đồ…' : `Không tải được lớp bản đồ${tileErrorCount ? ` (${tileErrorCount} ô lỗi)` : ''}. Bạn vẫn có thể chọn ghim; hãy thử tải lại bản đồ.`}
        {mapState === 'error' && <button type="button" className="secondary smallBtn" onClick={() => setRetry(value => value + 1)}>Thử tải lại</button>}
      </div>}
    </div>
    <div className="commercialLocationActions">
      <button type="button" className="secondary" disabled={disabled}
        onClick={() => { if (view.current) selectPoint.current(view.current.getCenter()) }}>Đặt ghim tại tâm bản đồ</button>
      <small>Chạm điểm cần chọn hoặc kéo ghim. Lớp bản đồ: {tileUrl === OSM_TILE_URL ? 'OpenStreetMap' : 'nhà cung cấp đã cấu hình'}.</small>
    </div>
  </div>
}
