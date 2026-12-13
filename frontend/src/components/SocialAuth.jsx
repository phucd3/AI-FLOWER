import { useEffect, useId, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Check, Link2, LockKeyhole, ShieldCheck } from 'lucide-react'
import PasswordField from './PasswordField'
import { COMMERCIAL_LIVE, COOKIE_SESSION, api } from '../services/api'
import { commercialTermsVersion, COMMERCIAL_TERMS_RESTART, matchesCommercialTerms } from '../utils/commercialTerms'
import './socialAuth.css'

const labels = { google: 'Google', facebook: 'Facebook' }
const resultText = {
  terms_changed: COMMERCIAL_TERMS_RESTART,
  linked: 'Đã liên kết tài khoản đăng nhập.',
  link_required: 'Hãy xác minh tài khoản AI FLOWER hiện có bằng email và mật khẩu, sau đó vào Cài đặt → Đăng nhập liên kết để thêm phương thức vừa chọn.',
  register_required: 'Email Google này chưa có tài khoản AI FLOWER. Hãy chuyển sang trang Đăng ký, đồng ý điều khoản và chọn Tiếp tục với Google để tạo tài khoản Khách hàng.',
  social_role_unsupported: 'Tài khoản thuộc vai trò Quản trị viên hoặc Tài xế không hỗ trợ đăng nhập hay liên kết Google. Vui lòng đăng nhập bằng email và mật khẩu.',
  verify_email_first: 'Hãy đăng ký hoặc xác thực email bằng OTP, sau đó đăng nhập và liên kết Google trong Cài đặt.',
  signup_unavailable: 'Tài khoản Google này chưa đủ điều kiện tạo tài khoản AI FLOWER. Nếu đã có tài khoản, hãy đăng nhập bằng email và liên kết Google trong phần cài đặt.',
  link_email_conflict: 'Email Google này thuộc một tài khoản AI FLOWER khác. Hãy đăng nhập và xác minh tài khoản AI FLOWER có email đó trước khi liên kết.',
  conflict: 'Tài khoản nhà cung cấp này đã được liên kết. Hãy chọn tài khoản khác.',
  invalid: 'Yêu cầu đăng nhập đã hết hạn hoặc đã dùng. Hãy bắt đầu lại.',
  failed: 'Xác thực bị hủy hoặc chưa hoàn tất. Bạn có thể thử lại.',
  disabled: 'Nhà cung cấp đăng nhập chưa khả dụng.',
}

async function begin(provider, action, password, termsVersion) {
  const result = await api.startSocial(provider, {
    action, password, terms_version: termsVersion,
    ...(COMMERCIAL_LIVE && action === 'register' ? { accept_terms: true, terms_document_version: commercialTermsVersion(import.meta.env) } : {}),
  })
  const url = new URL(result.authorization_url)
  const destination = provider === 'google'
    ? url.hostname === 'accounts.google.com' && url.pathname === '/o/oauth2/v2/auth'
    : url.hostname === 'www.facebook.com' && /^\/v\d+\.\d+\/dialog\/oauth$/.test(url.pathname)
  if (!destination || url.protocol !== 'https:' || url.port || url.username || url.password) {
    throw new Error('Địa chỉ xác thực không hợp lệ.')
  }
  window.location.assign(url.href)
}

function SocialResult() {
  const { pathname, search } = useLocation()
  const result = new URLSearchParams(search).get('social')
  if (!Object.hasOwn(resultText, result)) return null
  return <p className="socialResult" data-kind={result === 'linked' ? 'success' : 'error'} role={result === 'linked' ? 'status' : 'alert'}>
    {resultText[result]}
    {result === 'register_required' && pathname !== '/register' && <> <Link to="/register">Đi tới trang Đăng ký</Link></>}
    {result === 'link_required' && pathname !== '/login' && <> <Link to="/login">Đi tới trang Đăng nhập</Link></>}
  </p>
}

export function SocialLogin({ disabled, registering = false, options, acceptedTerms }) {
  const [providers, setProviders] = useState([])
  const [active, setActive] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    if (!COOKIE_SESSION) return
    let mounted = true
    api.socialProviders().then(result => {
      if (mounted && Array.isArray(result?.providers)) {
        setProviders(result.providers.filter(provider => typeof provider === 'string'))
      }
    }).catch(() => {})
    const resetAfterBack = event => { if (event.persisted) setActive('') }
    window.addEventListener('pageshow', resetAfterBack)
    return () => {
      mounted = false
      window.removeEventListener('pageshow', resetAfterBack)
    }
  }, [])
  const login = async provider => {
    setActive(provider)
    setError('')
    try {
      if (registering && options?.google_public && !acceptedTerms) {
        const termsEl = document.getElementById('register-terms-checkbox')
        termsEl?.scrollIntoView({ behavior: 'smooth', block: 'center' })
        termsEl?.focus()
        throw new Error('Vui lòng đồng ý điều khoản và chính sách bảo mật để đăng ký bằng Google.')
      }
      const action = registering && options?.google_public ? 'register' : 'login'
      if (COMMERCIAL_LIVE && action === 'register' && !matchesCommercialTerms(options, import.meta.env)) {
        throw new Error(COMMERCIAL_TERMS_RESTART)
      }
      await begin(provider, action, undefined, action === 'register' ? options.terms_version : undefined)
    }
    catch (err) { setActive(''); setError(err.message) }
  }
  const displayed = registering ? providers.filter(provider => provider === 'google' && (options?.google_public || options?.google_test)) : providers
  return <>
    <SocialResult />
    {displayed.length > 0 && <div className="socialAuth" aria-label="Phương thức đăng nhập khác">
      <div className="socialButtons">
        {displayed.filter(provider => Object.hasOwn(labels, provider)).map(provider =>
          <button type="button" className={provider === 'google' ? 'googleSignIn' : 'secondary'}
            key={provider} disabled={disabled || Boolean(active)} aria-busy={active === provider}
            onClick={() => login(provider)}>
            {provider === 'google' && <img src="/brand/google/g-logo.png" alt="" width="18" height="18" />}
            {active === provider ? `Đang mở ${labels[provider]}…` : `Tiếp tục với ${labels[provider]}`}
          </button>)}
      </div>
      {error && <p className="socialResult" role="alert">{error}</p>}
      <div className="socialDivider">{registering ? 'Hoặc đăng ký bằng email' : 'Hoặc dùng email'}</div>
    </div>}
  </>
}

export function SocialConnections() {
  const [data, setData] = useState(null)
  const [provider, setProvider] = useState(null)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const headingId = useId()
  const confirmId = useId()
  const actionTrigger = useRef(null)
  useEffect(() => {
    if (!COOKIE_SESSION) return
    let mounted = true
    api.socialLinks().then(result => {
      if (mounted && Array.isArray(result?.providers) && Array.isArray(result?.linked)) {
        setData({
          providers: result.providers.filter(item => typeof item === 'string'),
          linked: result.linked.filter(item => typeof item === 'string'),
        })
      }
    }).catch(() => {})
    return () => { mounted = false }
  }, [])
  const closeConfirmation = () => {
    setProvider(null)
    setPassword('')
    setError('')
    requestAnimationFrame(() => actionTrigger.current?.focus())
  }
  const isLinked = data?.linked.includes(provider)

  const change = async event => {
    event.preventDefault()
    if (busy || !provider || !password) return
    setBusy(true)
    setError('')
    try {
      if (isLinked) {
        await api.unlinkSocial(provider, password)
        setData(current => ({ ...current, linked: current.linked.filter(item => item !== provider) }))
        setMessage(`Đã hủy liên kết ${labels[provider]}.`)
        closeConfirmation()
      } else await begin(provider, 'link', password)
    } catch (err) { setError(err.message) }
    finally { setBusy(false); setPassword('') }
  }
  if (!data?.providers.length) return null
  return <section className="dataCard socialConnections" aria-labelledby={headingId}>
    <div className="socialConnectionsHeader">
      <span className="socialSecurityIcon"><ShieldCheck size={22} aria-hidden="true" /></span>
      <div>
        <h2 id={headingId}>Đăng nhập liên kết</h2>
        <p>Quản lý các phương thức đăng nhập vào tài khoản AI FLOWER.</p>
      </div>
    </div>
    {!provider && !message && <SocialResult />}
    {message && <p className="socialResult" data-kind="success" role="status">{message}</p>}
    <ul className="socialProviderList">
      {[...new Set([...data.providers, ...data.linked])].filter(item => Object.hasOwn(labels, item)).map(item => {
        const linked = data.linked.includes(item)
        return <li className="socialProviderRow" key={item}>
          <span className="socialProviderIcon" aria-hidden="true">
            {item === 'google' ? <img src="/brand/google/g-logo.png" alt="" width="20" height="20" /> : <Link2 size={20} />}
          </span>
          <div className="socialProviderInfo">
            <strong>{labels[item]}</strong>
            <span className="socialProviderStatus" data-linked={linked}>
              {linked && <Check size={14} aria-hidden="true" />}{linked ? 'Đã liên kết' : 'Chưa liên kết'}
            </span>
          </div>
          <button type="button" className="secondary socialProviderAction" disabled={busy}
            aria-expanded={provider === item} aria-controls={provider === item ? confirmId : undefined}
            aria-label={`${linked ? 'Hủy liên kết' : 'Liên kết'} ${labels[item]}`}
            onClick={event => {
              actionTrigger.current = event.currentTarget
              if (provider === item) { closeConfirmation(); return }
              setPassword('')
              setError('')
              setMessage('')
              setProvider(item)
            }}>{linked ? 'Hủy liên kết' : 'Liên kết'}</button>
        </li>
      })}
    </ul>
    {provider && <form className="socialConfirmation" id={confirmId} onSubmit={change} key={provider}>
      <div>
        <h3>{isLinked ? 'Hủy liên kết' : 'Liên kết'} {labels[provider]}</h3>
        <p>{isLinked
          ? 'Sau khi hủy, bạn sẽ đăng nhập bằng mật khẩu hoặc phương thức liên kết khác.'
          : `Nhập mật khẩu AI FLOWER hiện tại để tiếp tục với ${labels[provider]}.`}</p>
      </div>
      <PasswordField label="Mật khẩu hiện tại" name="password" autoComplete="current-password" value={password}
        icon={<LockKeyhole size={17} />} maxLength={72} autoFocus onChange={event => setPassword(event.target.value)} />
      <Link className="socialRecovery" to="/forgot-password">Quên mật khẩu?</Link>
      {error && <p className="socialResult" data-kind="error" role="alert">{error}</p>}
      <div className="socialConfirmationActions">
        <button type="button" className="secondary" disabled={busy} onClick={closeConfirmation}>Quay lại</button>
        <button type="submit" className="primary" disabled={busy || !password}>
          {busy ? 'Đang xử lý…' : isLinked ? 'Xác nhận hủy liên kết' : `Tiếp tục với ${labels[provider]}`}
        </button>
      </div>
    </form>}
  </section>
}
