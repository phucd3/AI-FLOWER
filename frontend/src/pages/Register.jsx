import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, BadgeCheck, Check, CheckCircle2, Loader2, Lock, Mail, ShieldCheck, ShoppingBag, Sparkles, Store, UserRound, XCircle } from 'lucide-react'
import AuthShell from '../components/AuthShell'
import AuthField from '../components/AuthField'
import PasswordField from '../components/PasswordField'
import OtpInput from '../components/OtpInput'
import { SocialLogin } from '../components/SocialAuth'
import { ACADEMIC_DEMO, api } from '../services/api'
import { useStore } from '../context/StoreContext'
import { authMessage } from '../utils/authMessages'

const RESEND_SECONDS = 60
const TABS = [{ to: '/login', label: 'Đăng nhập' }, { to: '/register', label: 'Đăng ký' }]

const ROLES = [
  { value: 'CUSTOMER', label: 'Khách hàng', text: 'Mua hoa, theo dõi đơn, chat cùng shop', icon: <ShoppingBag size={16} /> },
  { value: 'SELLER', label: 'Người bán', text: 'Mở gian hàng, quản lý hoa và đơn', icon: <Store size={16} /> },
]

const RULES = [
  { key: 'length', label: 'Ít nhất 6 ký tự', test: value => value.length >= 6 },
  { key: 'case', label: 'Có chữ hoa và chữ thường', test: value => /[a-z]/.test(value) && /[A-Z]/.test(value) },
  { key: 'digit', label: 'Có ít nhất một chữ số', test: value => /\d/.test(value) },
]

const POINTS = [
  { icon: <ShoppingBag size={16} />, title: 'Tài khoản khách hàng', text: 'Lưu địa chỉ nhận hoa, đặt nhanh và nhận gợi ý AI theo từng dịp.' },
  { icon: <Store size={16} />, title: 'Tài khoản người bán', text: 'Đăng sản phẩm, quản lý tồn kho, báo giá và hẹn khung giờ giao.' },
  { icon: <ShieldCheck size={16} />, title: 'Xác thực email bằng OTP', text: 'Mã 6 số dùng một lần giúp bảo vệ tài khoản và đơn hoa của bạn.' },
]

export default function Register() {
  const { login } = useStore()
  const navigate = useNavigate()
  const [form, setForm] = useState({
    full_name: '',
    email: '',
    password: '',
    confirm_password: '',
    role: 'CUSTOMER',
    business_name: '',
  })
  const [step, setStep] = useState('form')
  const [otp, setOtp] = useState('')
  const [otpLocked, setOtpLocked] = useState(false)
  const [resendSeconds, setResendSeconds] = useState(0)
  const [resendDeadline, setResendDeadline] = useState(0)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [saving, setSaving] = useState(false)
  const [readingDemoOtp, setReadingDemoOtp] = useState(false)
  const [shaking, setShaking] = useState(false)
  const requestInProgress = useRef(false)
  const busy = saving || readingDemoOtp
  const set = (key, value) => setForm(current => ({ ...current, [key]: value }))

  useEffect(() => {
    if (!resendDeadline) return undefined
    const timer = window.setInterval(() => {
      const remaining = Math.max(0, Math.ceil((resendDeadline - Date.now()) / 1000))
      setResendSeconds(remaining)
      if (remaining === 0) setResendDeadline(0)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [resendDeadline])

  const startResendCooldown = () => {
    setResendDeadline(Date.now() + RESEND_SECONDS * 1000)
    setResendSeconds(RESEND_SECONDS)
  }

  const fail = message => {
    setError(message)
    setShaking(true)
    window.setTimeout(() => setShaking(false), 620)
  }

  const showOtpStep = () => {
    setStep('otp')
    setOtp('')
    setOtpLocked(false)
    startResendCooldown()
  }

  const beginRequest = () => {
    if (requestInProgress.current) return false
    requestInProgress.current = true
    return true
  }

  const editRegistration = () => {
    if (requestInProgress.current) return
    setStep('form')
    setOtp('')
    setError('')
    setInfo('')
  }

  const submit = async event => {
    event.preventDefault()
    if (requestInProgress.current) return
    setError('')
    setInfo('')
    if (form.password !== form.confirm_password) {
      fail('Mật khẩu xác nhận không khớp.')
      return
    }
    if (form.role === 'SELLER' && !form.business_name.trim()) {
      fail('Vui lòng nhập tên doanh nghiệp hoặc tên shop.')
      return
    }
    if (!beginRequest()) return
    setSaving(true)
    try {
      await api.register({
        full_name: form.full_name.trim(),
        email: form.email.trim(),
        password: form.password,
        role: form.role,
        business_name: form.role === 'SELLER' ? form.business_name.trim() : null,
      })
      showOtpStep()
    } catch (registrationError) {
      if (registrationError.message === 'Email already exists') {
        try {
          const result = await api.resendVerification(form.email.trim())
          showOtpStep()
          setInfo(result.message)
        } catch (resendError) {
          if (resendError.status === 429) showOtpStep()
          fail(authMessage(resendError))
        }
      } else {
        fail(authMessage(registrationError))
      }
    } finally {
      requestInProgress.current = false
      setSaving(false)
    }
  }

  const verify = async rawCode => {
    if (requestInProgress.current || otpLocked) return
    const code = String(rawCode ?? otp).replace(/\D/g, '')
    if (code.length !== 6) {
      fail('Vui lòng nhập đủ 6 chữ số của mã OTP.')
      return
    }
    if (!beginRequest()) return
    setError('')
    setInfo('')
    setSaving(true)
    try {
      try {
        await api.verifyEmail(form.email.trim(), code, form.password)
      } catch (verificationError) {
        setOtp('')
        if (verificationError.status === 429) setOtpLocked(true)
        fail(authMessage(verificationError))
        return
      }
      const signedIn = await login(form.email.trim(), form.password)
      navigate(signedIn.role === 'SELLER' ? '/seller' : '/', { replace: true })
    } catch {
      navigate('/login', { replace: true })
    } finally {
      requestInProgress.current = false
      setSaving(false)
    }
  }

  const resend = async () => {
    if (resendSeconds > 0 || !beginRequest()) return
    setError('')
    setInfo('')
    setSaving(true)
    try {
      const result = await api.resendVerification(form.email.trim())
      setOtp('')
      setOtpLocked(false)
      startResendCooldown()
      setInfo(result.message)
    } catch (resendError) {
      if (resendError.status === 429) startResendCooldown()
      fail(authMessage(resendError))
    } finally {
      requestInProgress.current = false
      setSaving(false)
    }
  }

  const readLocalDemoOtp = async () => {
    if (otpLocked || !beginRequest()) return
    setError(''); setReadingDemoOtp(true)
    try {
      const result = await api.demoOtp(form.email.trim())
      setOtp(result.code)
      setInfo('Mã OTP ngẫu nhiên được đọc từ mail sink cục bộ của demo. Mã vẫn cần xác minh và chỉ dùng một lần.')
    } catch (demoOtpError) { fail(authMessage(demoOtpError)) }
    finally {
      requestInProgress.current = false
      setReadingDemoOtp(false)
    }
  }

  return <AuthShell
    badge="TẠO TÀI KHOẢN FLOWERAI"
    title="Bắt đầu hành trình trao gửi yêu thương."
    text={ACADEMIC_DEMO ? "Tạo tài khoản để đặt hoa và theo dõi đơn hàng." : "Mua hoa hoặc mở gian hàng của riêng bạn."}
    points={ACADEMIC_DEMO ? [POINTS[0], POINTS[2]] : POINTS}
    quote={ACADEMIC_DEMO ? undefined : { text: 'Gian hàng của tôi lên đơn đều nhờ khách tìm thấy hoa qua gợi ý AI.', author: 'Han River Flowers · Hải Châu, Đà Nẵng' }}
    tabs={TABS}
  >
    <div className={`authCard${shaking ? ' isShaking' : ''}`}>
      <div className="authHead">
        <span className="eyebrow">FLOWERAI ACCOUNT</span>
        <h1>{step === 'form' ? 'Tạo tài khoản' : 'Xác thực email'}</h1>
        <p>{step === 'form' ? 'Nhập email của bạn để nhận mã xác thực 6 số.' : 'Nhập mã 6 số vừa được gửi tới email của bạn để kích hoạt tài khoản.'}</p>
      </div>
      {step === 'form' && <SocialLogin disabled={saving} registering />}
      <div className={`authSteps${step === 'otp' ? ' isSecond' : ''}`}>
        <span className={`authStep${step === 'form' ? ' isActive' : ' isDone'}`}><i>{step === 'form' ? '1' : <Check size={11} />}</i>Thông tin</span>
        <span className="authStepTrack" aria-hidden="true"><i /></span>
        <span className={`authStep${step === 'otp' ? ' isActive' : ''}`}><i>2</i>Xác thực OTP</span>
      </div>
      <div className={step === "otp" ? "authStepBody authOtpStep" : "authStepBody"} key={step}>
        {step === 'form' ? <form className="authForm" onSubmit={submit}>
          <AuthField
            label="Họ và tên"
            icon={<UserRound size={16} />}
            value={form.full_name}
            onChange={event => set('full_name', event.target.value)}
            minLength="2"
            required
            autoComplete="name"
          />
          <AuthField
            label="Email"
            icon={<Mail size={16} />}
            type="email"
            value={form.email}
            onChange={event => set('email', event.target.value)}
            required
            autoComplete="email"
          />
          {!ACADEMIC_DEMO && <div className="authBlock">
            <span className="authBlockLabel">Bạn tham gia với vai trò</span>
            <div className="authRolePicker" role="radiogroup" aria-label="Vai trò tài khoản">
              {ROLES.map(option => <button
                type="button"
                key={option.value}
                role="radio"
                aria-checked={form.role === option.value}
                className={`authRole${form.role === option.value ? ' isActive' : ''}`}
                onClick={() => set('role', option.value)}
              >
                <span className="authRoleIcon" aria-hidden="true">{option.icon}</span>
                <span><b>{option.label}</b><small>{option.text}</small></span>
                <span className="authRoleBadge" aria-hidden="true"><BadgeCheck size={15} /></span>
              </button>)}
            </div>
          </div>}
          {form.role === 'SELLER' && <div className="authReveal">
            <AuthField
              label="Tên shop / doanh nghiệp"
              icon={<Store size={16} />}
              value={form.business_name}
              onChange={event => set('business_name', event.target.value)}
              minLength="2"
              required
            />
          </div>}
          <PasswordField
            label="Mật khẩu"
            icon={<Lock size={16} />}
            value={form.password}
            onChange={event => set('password', event.target.value)}
            minLength="6"
            required
            autoComplete="new-password"
            showStrength
          />
          <ul className="authRules">
            {RULES.map(rule => <li key={rule.key} className={`authRule${rule.test(form.password) ? ' isDone' : ''}`}>
              <Check size={12} />
              {rule.label}
            </li>)}
          </ul>
          <div className="authBlock">
            <PasswordField
              label="Xác nhận mật khẩu"
              icon={<ShieldCheck size={16} />}
              value={form.confirm_password}
              onChange={event => set('confirm_password', event.target.value)}
              minLength="6"
              required
              autoComplete="new-password"
            />
            {form.confirm_password && <div className={`authMatch${form.password === form.confirm_password ? ' isOk' : ' isBad'}`}>
              {form.password === form.confirm_password ? <><CheckCircle2 size={13} /> Mật khẩu xác nhận đã khớp</> : <><XCircle size={13} /> Mật khẩu xác nhận chưa khớp</>}
            </div>}
          </div>
          {error && <div className="authNotice" role="alert">{error}</div>}
          <button className="authSubmit" disabled={saving}>
            {saving ? <Loader2 size={16} className="authSpin" /> : <Sparkles size={16} />}
            <span>{saving ? 'Đang tạo tài khoản...' : 'Đăng ký & nhận mã OTP'}</span>
          </button>
        </form> : <form className="authForm" onSubmit={event => { event.preventDefault(); verify() }}>
          <div className="authChip">
            <Mail size={13} />
            <span>Mã đã gửi tới <b>{form.email}</b></span>
            <button type="button" disabled={busy} onClick={editRegistration}>Đổi</button>
          </div>
          <OtpInput
            value={otp}
            onChange={setOtp}
            disabled={busy || otpLocked}
            autoFocus={!busy && !otpLocked}
            invalid={Boolean(error)}
            onComplete={verify}
          />
          {import.meta.env.MODE === 'demo' && <button type="button" className="authLink demoOtpButton" disabled={busy || otpLocked} onClick={readLocalDemoOtp}>{readingDemoOtp ? 'Đang đọc mail sink cục bộ…' : 'Đọc OTP từ mail sink demo cục bộ'}</button>}
          {info && <div className="authNotice isInfo" role="status">{info}</div>}
          {error && <div className="authNotice" role="alert">{error}</div>}
          <div className="otpMeta">
            <span className="otpCountdown">
              <span className="otpRing" style={{ '--pct': `${Math.round((resendSeconds / RESEND_SECONDS) * 100)}%` }} aria-hidden="true"><span>{resendSeconds}</span></span>
              {resendSeconds > 0 ? 'Có thể gửi lại mã sau' : 'Chưa nhận được mã?'}
            </span>
            <button type="button" className="authLink" disabled={resendSeconds > 0 || busy} onClick={resend}>Gửi lại mã OTP</button>
          </div>
          <button className="authSubmit" disabled={busy || otpLocked}>
            {saving ? <Loader2 size={16} className="authSpin" /> : <ShieldCheck size={16} />}
            <span>{saving ? 'Đang xác thực...' : 'Xác thực email'}</span>
          </button>
          <button type="button" className="authGhost" disabled={busy} onClick={editRegistration}>
            <ArrowLeft size={14} /> Quay lại thông tin đăng ký
          </button>
        </form>}
      </div>
      <p className="authFoot">Đã có tài khoản? <Link className="authLink" to="/login">Đăng nhập</Link></p>
    </div>
  </AuthShell>
}

