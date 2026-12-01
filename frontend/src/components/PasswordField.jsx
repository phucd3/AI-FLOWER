import { useId, useState } from 'react'
import { Eye, EyeOff } from 'lucide-react'

export const STRENGTH_LABELS = ['Rất yếu', 'Yếu', 'Trung bình', 'Mạnh', 'Rất mạnh']

export function scorePassword(value = '') {
  if (!value) return 0
  let score = 0
  if (value.length >= 6) score += 1
  if (value.length >= 10) score += 1
  if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score += 1
  if (/\d/.test(value)) score += 1
  if (/[^A-Za-z0-9]/.test(value)) score += 1
  return Math.min(score, 4)
}

/* Password input with show/hide toggle and an animated strength meter. */
export default function PasswordField({ label, value, onChange, showStrength = false, icon, hint, error, ...inputProps }) {
  const inputId = useId()
  const [focused, setFocused] = useState(false)
  const [visible, setVisible] = useState(false)
  const level = showStrength ? scorePassword(value) : 0
  const classes = [
    'authField',
    'hasTrailing',
    icon ? 'hasIcon' : '',
    focused ? 'isFocused' : '',
    String(value ?? '').length > 0 ? 'hasValue' : '',
  ].filter(Boolean).join(' ')
  return <div className="authPassword">
    <label className={classes} htmlFor={inputId}>
      {icon && <span className="authFieldIcon" aria-hidden="true">{icon}</span>}
      <input
        {...inputProps}
        id={inputId}
        aria-invalid={error ? true : inputProps['aria-invalid']}
        aria-describedby={[hint && (inputId + '-hint'), error && (inputId + '-error'), inputProps['aria-describedby']].filter(Boolean).join(' ') || undefined}
        type={visible ? 'text' : 'password'}
        value={value}
        onChange={onChange}
        placeholder=" "
        onFocus={event => { setFocused(true); inputProps.onFocus?.(event) }}
        onBlur={event => { setFocused(false); inputProps.onBlur?.(event) }}
      />
      <span className="authFieldLabel">{label}</span>
      <button type="button" className="authFieldToggle" onClick={() => setVisible(current => !current)} aria-label={visible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}>
        {visible ? <EyeOff size={16} /> : <Eye size={16} />}
      </button>
      <span className="authFieldLine" aria-hidden="true" />
    </label>
    {showStrength && String(value ?? '').length > 0 && <div className="authMeter" data-level={level} aria-hidden="true">
      <span className="authMeterBars">
        {[0, 1, 2, 3].map(index => <i key={index} className={index < level ? 'isOn' : ''} />)}
      </span>
      <small>Độ mạnh mật khẩu: {STRENGTH_LABELS[level]}</small>
    </div>}
    {hint && <small id={inputId + '-hint'} className="authFieldHint">{hint}</small>}
    {error && <div id={inputId + '-error'} className="authMatch isBad" role="alert">{error}</div>}
  </div>
}
