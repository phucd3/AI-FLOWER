import { ACADEMIC_DEMO } from '../services/api'

const nameError = 'Họ tên phải có từ 2 đến 120 ký tự, gồm chữ cái và dấu phân cách hợp lệ.'
const phoneError = 'Số điện thoại cần là số Việt Nam hợp lệ hoặc có mã quốc gia bắt đầu bằng +.'
const format = value => value.normalize('NFC').replace(/\p{Zs}/gu, ' ')
const namePattern = /^\p{L}[\p{L}\p{M}]*(?:[ ‐‑'’-]\p{L}[\p{L}\p{M}]*)*$/u

export function contactError(kind, value) {
  if (ACADEMIC_DEMO) return ''
  const message = kind === 'phone' ? phoneError : nameError
  if (typeof value !== 'string' || /\p{C}/u.test(value)) return message
  const raw = format(value).replace(/^ +| +$/g, '')
  if (kind === 'name') {
    const compact = raw.replace(/ +/g, ' ')
    return Array.from(compact).length >= 2 && Array.from(compact).length <= 120 && namePattern.test(compact) ? '' : message
  }
  if (raw.length > 30 || !/^\+?[0-9]+(?:[ -]+[0-9]+)*$/.test(raw)) return message
  const number = raw.replace(/[ -]/g, '').replace(/^\+84/, '0')
  return /^(?:0(?:[35789][0-9]{8}|2[0-9]{9})|\+[1-9][0-9]{7,14})$/.test(number) ? '' : message
}

export default function ContactFieldError({ kind = 'name', value, showEmpty = false }) {
  const error = value || showEmpty ? contactError(kind, value) : ''
  return error ? <small role="alert" style={{ color: 'var(--c-danger, #992e26)' }}>{error}</small> : null
}
