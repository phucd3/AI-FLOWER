import { useId, useState } from 'react'

/* Floating-label input used across the auth pages (login / register / forgot password). */
export default function AuthField({ label, icon, hint, className = '', ...inputProps }) {
  const inputId = useId()
  const [focused, setFocused] = useState(false)
  const hasValue = String(inputProps.value ?? '').length > 0
  const classes = [
    'authField',
    icon ? 'hasIcon' : '',
    focused ? 'isFocused' : '',
    hasValue ? 'hasValue' : '',
    className,
  ].filter(Boolean).join(' ')
  return <div className="authFieldWrap">
    <label className={classes} htmlFor={inputId}>
      {icon && <span className="authFieldIcon" aria-hidden="true">{icon}</span>}
      <input
        {...inputProps}
        id={inputId}
        placeholder=" "
        onFocus={event => { setFocused(true); inputProps.onFocus?.(event) }}
        onBlur={event => { setFocused(false); inputProps.onBlur?.(event) }}
      />
      <span className="authFieldLabel">{label}</span>
      <span className="authFieldLine" aria-hidden="true" />
    </label>
    {hint && <small className="authFieldHint">{hint}</small>}
  </div>
}
