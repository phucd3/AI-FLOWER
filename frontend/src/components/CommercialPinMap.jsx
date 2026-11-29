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
  const [retry, setRetry] = useState(0)
  const [mapState, setMapState] = useState('loading')
  const [mapSource, setMapSource] = useState('raster')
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
      instance.remove(); view.current = null; markerRef.current = null
    }
  }, [])

  useEffect(() => {
    const instance = view.current
    if (!instance) return undefined
    let cancelled = false
    let usingFallback = false
    let loaded = false
    const layer = tileLayer(tileUrl, { maxZoom: 19, attribution: tileAttribution, updateWhenIdle: true,
      keepBuffer: 1, referrerPolicy: 'strict-origin-when-cross-origin' })
    let fallbackLayer
    let timeout
    setMapState('loading')
    setMapSource('raster')

    const switchToFallback = async () => {
      if (cancelled || usingFallback) return
      usingFallback = true
      window.clearTimeout(timeout)
      layer.off()
      layer.remove()
      setMapState('loading')
      setMapSource('openfreemap')
      timeout = window.setTimeout(() => setMapState('error'), 12000)
      try {
        const { openFreeMapLayer } = await import('./commercialMapFallback')
        if (cancelled) return
        fallbackLayer = openFreeMapLayer()
        fallbackLayer.addTo(instance)
        instance.invalidateSize({ pan: false })
        const vectorMap = fallbackLayer.getMaplibreMap()
        vectorMap.once('load', () => {
          window.clearTimeout(timeout)
          if (!cancelled) setMapState('ready')
        })
        vectorMap.on('error', event => {
          if (!cancelled && !event.sourceId && !vectorMap.isStyleLoaded()) {
            setMapState('error')
          }
        })
      } catch {
        window.clearTimeout(timeout)
        if (!cancelled) setMapState('error')
      }
    }

    layer.on('tileload', () => {
      loaded = true
      window.clearTimeout(timeout)
      setMapState('ready')
    })
    layer.on('loading', () => {
      loaded = false
      window.clearTimeout(timeout)
      timeout = window.setTimeout(switchToFallback, 6500)
    })
    // Leaflet still reads the tile layer's map after emitting "load".
    layer.on('load', () => { if (!loaded) queueMicrotask(switchToFallback) })
    timeout = window.setTimeout(switchToFallback, 6500)
    layer.addTo(instance)
    instance.invalidateSize({ pan: false })
    return () => {
      cancelled = true
      window.clearTimeout(timeout)
      layer.off()
      layer.remove()
      if (fallbackLayer && instance.hasLayer(fallbackLayer)) fallbackLayer.remove()
    }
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
      <div ref={container} className="commercialLocationMap" role="region" aria-label="Bản đồ chọn vị trí"
        aria-busy={mapState === 'loading'} data-map-source={mapSource} data-map-state={mapState}/>
      {mapState !== 'ready' && <div className={`commercialMapMessage ${mapState === 'error' ? 'isError' : ''}`} role={mapState === 'error' ? 'alert' : 'status'}>
        {mapState === 'loading'
          ? mapSource === 'openfreemap' ? 'Đang tải lớp bản đồ dự phòng…' : 'Đang tải lớp bản đồ…'
          : 'Không tải được lớp bản đồ. Bạn có thể thử lại hoặc chọn địa chỉ từ gợi ý VIETMAP.'}
        {mapState === 'error' && <button type="button" className="secondary smallBtn" onClick={() => setRetry(value => value + 1)}>Thử tải lại</button>}
      </div>}
    </div>
    <div className="commercialLocationActions">
      <button type="button" className="secondary" disabled={disabled}
        onClick={() => { if (view.current) selectPoint.current(view.current.getCenter()) }}>Đặt ghim tại tâm bản đồ</button>
      <small>Chạm điểm cần chọn hoặc kéo ghim. Lớp bản đồ: {mapSource === 'openfreemap'
        ? 'OpenFreeMap' : tileUrl === OSM_TILE_URL ? 'OpenStreetMap' : 'nhà cung cấp đã cấu hình'}.</small>
    </div>
  </div>
}
