import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, ArrowRight, KeyRound, Loader2, Mail, ShieldCheck } from 'lucide-react'
import AuthShell from '../components/AuthShell'
import AuthField from '../components/AuthField'
import PasswordField from '../components/PasswordField'
import OtpInput from '../components/OtpInput'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { confirmationError, newPasswordError, PASSWORD_POLICY_HINT } from '../utils/passwordPolicy'
import { authMessage } from '../utils/authMessages'

const LEGACY_RESEND_SECONDS = 60
const emptyForm = () => ({ email: '', code: '', new_password: '', confirm_password: '' })

const POINTS = [
  { icon: <KeyRound size={16} />, title: 'Mã OTP 6 số dùng một lần', text: 'Mã được gửi tới email đã đăng ký và hết hiệu lực sau ít phút.' },
  { icon: <ShieldCheck size={16} />, title: 'Mật khẩu mới an toàn hơn', text: 'Thanh đo độ mạnh giúp bạn tạo mật khẩu khó đoán ngay khi nhập.' },
  { icon: <Mail size={16} />, title: 'Yêu cầu khôi phục riêng tư', text: 'Thông báo trên trang không xác nhận email đã được đăng ký.' },
]

export default function ForgotPassword() {
  const [form, setForm] = useState(emptyForm)
  const [step, setStep] = useState('request')
  const [resendDeadline, setResendDeadline] = useState(0)
  const [cooldownEmail, setCooldownEmail] = useState('')
  const [resetDeadline, setResetDeadline] = useState(0)
  const [now, setNow] = useState(Date.now)
  const [info, setInfo] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const busy = useRef(false)
  const emailKey = form.email.trim().toLowerCase()
  const resendBlockedUntil = emailKey === cooldownEmail ? resendDeadline : 0
  const resendSeconds = Math.max(0, Math.ceil((resendBlockedUntil - now) / 1000))
  const resetSeconds = Math.max(0, Math.ceil((resetDeadline - now) / 1000))
  const countdownActive = resendSeconds > 0 || resetSeconds > 0
  const passwordError = COMMERCIAL_LIVE ? newPasswordError(form.new_password)
    : form.new_password.length < 6 ? 'Mật khẩu mới cần có ít nhất 6 ký tự.' : ''
  const confirmError = COMMERCIAL_LIVE ? confirmationError(form.new_password, form.confirm_password) : ''
  const codeError = submitted && form.code.length !== 6 ? 'Vui lòng nhập đủ 6 chữ số của mã khôi phục.' : ''

  useEffect(() => {
    if (!countdownActive) return undefined
    const update = () => setNow(Date.now())
    const timer = window.setInterval(update, 500)
    document.addEventListener('visibilitychange', update)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', update)
    }
  }, [countdownActive])

  const run = async (action, onError) => {
    if (busy.current) return
    busy.current = true
    setSaving(true)
    setError('')
    try {
      await action()
    } catch (requestError) {
      onError(requestError)
      setError(authMessage(requestError))
    } finally {
      busy.current = false
      setSaving(false)
    }
  }

  const cooldown = (setter, seconds) => {
    if (!Number.isFinite(seconds) || seconds <= 0) return
    const time = Date.now()
    setNow(time)
    setter(time + seconds * 1000)
  }

  const askForCode = event => {
    event?.preventDefault()
    if (Date.now() < resendBlockedUntil) return
    return run(async () => {
      const result = await api.forgotPassword(form.email.trim())
      setCooldownEmail(emailKey)
      cooldown(setResendDeadline, result.resend_after_seconds ?? (COMMERCIAL_LIVE ? 0 : LEGACY_RESEND_SECONDS))
      setInfo(result.message)
      setStep('reset')
    }, requestError => {
      if (!requestError.retryAfterSeconds) return
      setCooldownEmail(emailKey)
      cooldown(setResendDeadline, requestError.retryAfterSeconds)
    })
  }

  const editEmail = () => {
    if (busy.current) return
    setStep('request')
    setForm({ ...emptyForm(), email: form.email })
    setError('')
    setInfo('')
    setSubmitted(false)
    setResetDeadline(0)
  }

  const reset = event => {
    event.preventDefault()
    if (busy.current || Date.now() < resetDeadline) return
    setSubmitted(true)
    if (form.code.length !== 6 || passwordError || confirmError) return
    return run(async () => {
      const { email, code, new_password, confirm_password } = form
      await api.resetPassword({ email: email.trim(), code, new_password, ...(COMMERCIAL_LIVE ? { confirm_password } : {}) })
      setForm(emptyForm())
      setInfo('')
      setStep('done')
    }, requestError => cooldown(setResetDeadline, requestError.retryAfterSeconds))
  }

  return <AuthShell
    badge="KHÔI PHỤC TÀI KHOẢN"
    title="Lấy lại quyền truy cập chỉ trong vài bước."
    text="AI FLOWER gửi mã OTP 6 số tới email đã đăng ký để bạn đặt lại mật khẩu an toàn và tiếp tục theo dõi đơn hoa."
    points={POINTS}
  >
    <div className="authCard">
      {step === 'done' ? <div className="authSuccess">
        <span className="authCheckWrap" aria-hidden="true">
          <svg viewBox="0 0 52 52" width="46" height="46">
            <path className="authCheckPath" d="M14 27l9 9 16-19" />
          </svg>
        </span>
        <h1>Mật khẩu đã được cập nhật</h1>
        <p className="authSuccessText">Bạn có thể đăng nhập lại bằng mật khẩu mới và tiếp tục đặt hoa cho người bạn thương.</p>
        <Link className="authSubmit" to="/login">
          <ShieldCheck size={16} />
          <span>Đăng nhập ngay</span>
          <ArrowRight size={16} />
        </Link>
        <Link className="authBack" to="/">← Về trang chủ</Link>
      </div> : <>
        <div className="authHead">
          <span className="eyebrow">KHÔI PHỤC TÀI KHOẢN</span>
          <h1>{step === 'request' ? 'Quên mật khẩu' : 'Đặt lại mật khẩu'}</h1>
          <p>{step === 'request' ? 'Nhập email đã đăng ký để nhận mã OTP khôi phục.' : 'Nhập mã OTP trong email và chọn mật khẩu mới cho tài khoản.'}</p>
        </div>
        <div className="authStepBody" key={step}>
          {step === 'request' ? <form className="authForm" onSubmit={askForCode}>
            <AuthField
              label="Email"
              icon={<Mail size={16} />}
              type="email"
              value={form.email}
              onChange={event => setForm(current => ({ ...current, email: event.target.value }))}
              required
              disabled={saving}
              autoComplete="email"
              hint="Mã OTP sẽ được gửi tới hộp thư này."
            />
            {error && <div className="authNotice" role="alert">{error}</div>}
            <button className="authSubmit" disabled={saving || resendSeconds > 0}>
              {saving ? <Loader2 size={16} className="authSpin" /> : <KeyRound size={16} />}
              <span>{saving ? 'Đang gửi mã...' : resendSeconds ? 'Thử lại sau ' + resendSeconds + ' giây' : 'Gửi mã OTP khôi phục'}</span>
            </button>
          </form> : <form className="authForm" onSubmit={reset}>
            <div className="authChip">
              <Mail size={13} />
              <span>Email khôi phục <b>{form.email}</b></span>
              <button type="button" disabled={saving} onClick={editEmail}>Đổi email</button>
            </div>
            <OtpInput
              value={form.code}
              onChange={value => setForm(current => ({ ...current, code: value }))}
              disabled={saving}
              invalid={Boolean(codeError)}
            />
            {codeError && <div className="authMatch isBad" role="alert">{codeError}</div>}
            <PasswordField
              label="Mật khẩu mới"
              icon={<ShieldCheck size={16} />}
              value={form.new_password}
              onChange={event => setForm(current => ({ ...current, new_password: event.target.value }))}
              disabled={saving}
              required
              autoComplete="new-password"
              hint={COMMERCIAL_LIVE ? PASSWORD_POLICY_HINT : 'Ít nhất 6 ký tự.'}
              error={submitted || form.new_password ? passwordError : ''}
              showStrength
            />
            {COMMERCIAL_LIVE && <PasswordField
              label="Xác nhận mật khẩu mới"
              value={form.confirm_password}
              onChange={event => setForm(current => ({ ...current, confirm_password: event.target.value }))}
              autoComplete="new-password"
              required
              disabled={saving}
              error={submitted || form.confirm_password ? confirmError : ''}
            />}
            {info && <div className="authNotice isInfo" role="status">{info}</div>}
            {error && <div className="authNotice" role="alert">{error}</div>}
            <div className="otpMeta">
              <span className="otpCountdown">
                {resendSeconds > 0 ? 'Có thể gửi lại mã sau ' + resendSeconds + ' giây' : 'Chưa nhận được mã?'}
              </span>
              <button type="button" className="authLink" disabled={resendSeconds > 0 || saving} onClick={() => askForCode()}>Gửi lại mã OTP</button>
            </div>
            <button className="authSubmit" disabled={saving || resetSeconds > 0}>
              {saving ? <Loader2 size={16} className="authSpin" /> : <ShieldCheck size={16} />}
              <span>{saving ? 'Đang cập nhật...' : resetSeconds ? 'Thử lại sau ' + resetSeconds + ' giây' : 'Đặt lại mật khẩu'}</span>
            </button>
            <button type="button" className="authGhost" disabled={saving} onClick={editEmail}>
              <ArrowLeft size={14} /> Quay lại bước nhập email
            </button>
          </form>}
        </div>
        <p className="authFoot">Nhớ ra mật khẩu rồi? <Link className="authLink" to="/login">Đăng nhập</Link></p>
      </>}
    </div>
  </AuthShell>
}

