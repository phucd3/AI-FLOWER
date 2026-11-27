import { useEffect, useMemo, useRef, useState } from 'react'

const onlyDigits = raw => String(raw ?? '').replace(/\D/g, '')

/* Six animated OTP boxes: auto advance, paste support and auto submit when complete. */
export default function OtpInput({ value = '', onChange, length = 6, disabled = false, invalid = false, autoFocus = true, onComplete }) {
  const refs = useRef([])
  const [active, setActive] = useState(-1)
  const digits = useMemo(() => {
    const padded = String(value).padEnd(length, ' ').slice(0, length).split('')
    return padded.map(char => (/[0-9]/.test(char) ? char : ''))
  }, [value, length])

  useEffect(() => {
    if (autoFocus) refs.current[0]?.focus()
  }, [autoFocus])

  const focusCell = index => {
    const target = Math.max(0, Math.min(index, length - 1))
    refs.current[target]?.focus()
    refs.current[target]?.select()
  }

  const emit = next => {
    const compact = next.join('')
    onChange(compact)
    if (onlyDigits(compact).length === length) onComplete?.(compact)
  }

  const writeAt = (index, char) => {
    const next = digits.slice()
    next[index] = char
    emit(next)
  }

  const handleChange = (index, raw) => {
    const typed = onlyDigits(raw)
    if (!typed) {
      writeAt(index, '')
      return
    }
    const next = digits.slice()
    typed.split('').forEach((char, offset) => {
      if (index + offset < length) next[index + offset] = char
    })
    emit(next)
    focusCell(index + typed.length)
  }

  const handleKeyDown = (index, event) => {
    if (event.key === 'Backspace') {
      event.preventDefault()
      if (digits[index]) {
        writeAt(index, '')
        return
      }
      if (index > 0) {
        const next = digits.slice()
        next[index - 1] = ''
        emit(next)
        focusCell(index - 1)
      }
      return
    }
    if (event.key === 'ArrowLeft') { event.preventDefault(); focusCell(index - 1) }
    if (event.key === 'ArrowRight') { event.preventDefault(); focusCell(index + 1) }
  }

  const handlePaste = (index, event) => {
    const pasted = onlyDigits(event.clipboardData?.getData('text') || '')
    if (!pasted) return
    event.preventDefault()
    if (pasted.length >= length) {
      emit(pasted.slice(0, length).split(''))
      focusCell(length - 1)
      return
    }
    const next = digits.slice()
    pasted.split('').forEach((char, offset) => {
      if (index + offset < length) next[index + offset] = char
    })
    emit(next)
    focusCell(index + pasted.length)
  }

  return <div className={`otpGroup${invalid ? ' isInvalid' : ''}`} role="group" aria-label="Mã OTP 6 chữ số">
    {Array.from({ length }, (_, index) => <input
      key={index}
      ref={element => { refs.current[index] = element }}
      className={`otpCell${digits[index] ? ' isFilled' : ''}${active === index ? ' isActive' : ''}`}
      type="text"
      inputMode="numeric"
      autoComplete={index === 0 ? "one-time-code" : "off"}
      maxLength={index === 0 ? length : 1}
      value={digits[index]}
      disabled={disabled}
      aria-label={`Chữ số thứ ${index + 1}`}
      aria-invalid={invalid}
      onChange={event => handleChange(index, event.target.value)}
      onKeyDown={event => handleKeyDown(index, event)}
      onPaste={event => handlePaste(index, event)}
      onFocus={() => setActive(index)}
      onBlur={() => setActive(-1)}
    />)}
  </div>
}
