import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { ArrowRight, HeartHandshake, Loader2, Mail, ShieldCheck, Sparkles, Truck } from 'lucide-react'
import AuthShell from '../components/AuthShell'
import AuthField from '../components/AuthField'
import PasswordField from '../components/PasswordField'
import { SocialLogin } from '../components/SocialAuth'
import { useStore } from '../context/StoreContext'
import { COMMERCIAL_LIVE, SESSION_REPLACED_MESSAGE } from '../services/api'
import { authMessage } from '../utils/authMessages'
import { loginDestination } from '../utils/roleHome'

const TABS = [{ to: '/login', label: 'Đăng nhập' }, { to: '/register', label: 'Đăng ký' }]

const DEMO_ACCOUNTS = import.meta.env.MODE === 'demo' ? [
  { label: 'Khách hàng', email: 'customer@example.com', password: 'password123' },
  { label: 'Người bán', email: 'seller@example.com', password: 'password123' },
] : []

const POINTS = [
  { icon: <Sparkles size={16} />, title: 'AI hiểu đúng dịp bạn cần', text: 'Gợi ý bó hoa theo người nhận, ngân sách và sắc thái cảm xúc.' },
  { icon: <Truck size={16} />, title: 'Theo dõi từng chặng giao hoa', text: 'Xem trạng thái đơn và khung giờ giao ngay trong tài khoản.' },
  { icon: <HeartHandshake size={16} />, title: 'Trò chuyện cùng nhà vườn', text: 'Đặt mẫu riêng, nhận báo giá và chốt hoa trực tiếp trong chat.' },
]

export default function Login() {
  const { login, user } = useStore()
  const navigate = useNavigate()
  const location = useLocation()
  const replaced = COMMERCIAL_LIVE && new URLSearchParams(location.search).get('session') === 'replaced'
  const [savedEmail] = useState(() => {
    try { return localStorage.getItem('flowerai_remember_email') || '' }
    catch { return '' }
  })
  const [email, setEmail] = useState(savedEmail || DEMO_ACCOUNTS[0]?.email || '')
  const [password, setPassword] = useState(DEMO_ACCOUNTS[0]?.password || '')
  const [remember, setRemember] = useState(!COMMERCIAL_LIVE || Boolean(savedEmail))
  const pending = useRef(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [shaking, setShaking] = useState(false)

  useEffect(() => {
    if (user) {
      const destination = loginDestination(user.role, location.state?.from)
      // Load the image-search document with its path-specific camera policy.
      if (destination === '/image-search') window.location.replace(destination)
      else navigate(destination, { replace: true })
    }
  }, [user, navigate, location.state])

  const fail = message => {
    setError(message)
    setShaking(true)
    window.setTimeout(() => setShaking(false), 620)
  }

  const submit = async event => {
    event.preventDefault()
    if (pending.current) return
    pending.current = true
    setError('')
    setSaving(true)
    try {
      await login(email.trim(), password)
      setPassword('')
      try {
        if (remember) localStorage.setItem('flowerai_remember_email', email.trim())
        else localStorage.removeItem('flowerai_remember_email')
      } catch { /* Ghi nhớ email là tùy chọn. */ }
    } catch (loginError) {
      fail(authMessage(loginError))
    } finally {
      pending.current = false
      setSaving(false)
    }
  }

  return <AuthShell
    badge="CHÀO MỪNG TRỞ LẠI"
    title="Đăng nhập để tiếp tục hành trình trao hoa."
    text="Theo dõi đơn hoa, nhận tư vấn từ AI FLOWER và trò chuyện trực tiếp với nhà vườn — tất cả trong một tài khoản."
    points={POINTS}
    quote={{ text: 'Chốt bó hoa sinh nhật cho mẹ chỉ trong một cuộc chat với shop.', author: 'Ngọc Anh · Quận 3, TP.HCM' }}
    tabs={TABS}
  >
    <div className={`authCard${shaking ? ' isShaking' : ''}`}>
      <div className="authHead">
        <span className="eyebrow">TÀI KHOẢN AI FLOWER</span>
        <h1>Đăng nhập</h1>
        <p>Đăng nhập để xem giỏ hoa, đơn mua và kênh người bán của bạn.</p>
      </div>
      {replaced && <p className="authNotice" role="alert">{SESSION_REPLACED_MESSAGE}</p>}
      <SocialLogin disabled={saving} />
      <form className="authForm" onSubmit={submit}>
        <AuthField
          label="Email"
          icon={<Mail size={16} />}
          type="email"
          value={email}
          onChange={event => setEmail(event.target.value)}
          required
          disabled={saving}
          autoComplete="email"
        />
        <PasswordField
          label="Mật khẩu"
          icon={<ShieldCheck size={16} />}
          value={password}
          onChange={event => setPassword(event.target.value)}
          required
          disabled={saving}
          autoComplete="current-password"
        />
        {error && <div className="authNotice" role="alert">{error}</div>}
        <div className="authMeta">
          <label className="authRemember">
            <input type="checkbox" disabled={saving} checked={remember} onChange={event => {
              setRemember(event.target.checked)
              if (COMMERCIAL_LIVE && !event.target.checked) {
                try { localStorage.removeItem('flowerai_remember_email') } catch { /* Bộ nhớ có thể bị chặn. */ }
              }
            }} />
            Ghi nhớ email
          </label>
          <Link className="authLink" to="/forgot-password">Quên mật khẩu?</Link>
        </div>
        <button className="authSubmit" disabled={saving}>
          {saving ? <Loader2 size={16} className="authSpin" /> : <ShieldCheck size={16} />}
          <span>{saving ? 'Đang đăng nhập...' : 'Đăng nhập'}</span>
          {!saving && <ArrowRight size={16} />}
        </button>
      </form>
      {DEMO_ACCOUNTS.length > 0 && <div className="authQuick">
        <span className="authQuickLabel">Điền nhanh tài khoản demo</span>
        <div className="authQuickRow">
          {DEMO_ACCOUNTS.map(account => <button
            type="button"
            key={account.email}
            className="authQuickChip"
            onClick={() => { setEmail(account.email); setPassword(account.password); setError('') }}
          >
            <b>{account.label}</b>
            <small>{account.email}</small>
          </button>)}
        </div>
      </div>}
      <p className="authFoot">Chưa có tài khoản? <Link className="authLink" to="/register">Tạo tài khoản mới</Link></p>
      <Link className="authBack" to="/">← Về trang chủ</Link>
    </div>
  </AuthShell>
}
