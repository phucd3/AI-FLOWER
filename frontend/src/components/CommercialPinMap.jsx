import { useEffect, useRef } from 'react'
import { divIcon, map, marker, tileLayer } from 'leaflet'
import 'leaflet/dist/leaflet.css'

const pinIcon = divIcon({ className: 'commercialLocationMarker', iconSize: [28, 28], iconAnchor: [14, 28] })
const tileUrl = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'

export default function CommercialPinMap({ pin, center, zoom, disabled, onPin }) {
  const container = useRef(null)
  const view = useRef(null)
  const markerRef = useRef(null)
  const selectPoint = useRef(null)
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
    tileLayer(tileUrl, {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(instance)
    instance.on('click', event => selectPoint.current(event.latlng))
    return () => { instance.remove(); view.current = null; markerRef.current = null }
  }, [])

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
    <div ref={container} className="commercialLocationMap" role="region" aria-label="Bản đồ chọn vị trí"/>
    <div className="commercialLocationActions">
      <button type="button" className="secondary" disabled={disabled}
        onClick={() => { if (view.current) selectPoint.current(view.current.getCenter()) }}>Đặt ghim tại tâm bản đồ</button>
      <small>Chạm điểm cần chọn, kéo ghim hoặc dùng phím mũi tên để di chuyển bản đồ.</small>
    </div>
  </div>
}
