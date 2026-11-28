import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, ArrowRight, KeyRound, Loader2, Mail, ShieldCheck } from 'lucide-react'
import AuthShell from '../components/AuthShell'
import AuthField from '../components/AuthField'
import PasswordField from '../components/PasswordField'
import OtpInput from '../components/OtpInput'
import { api } from '../services/api'
import { authMessage } from '../utils/authMessages'

const RESEND_SECONDS = 60

const POINTS = [
  { icon: <KeyRound size={16} />, title: 'Mã OTP 6 số dùng một lần', text: 'Mã được gửi tới email đã đăng ký và hết hiệu lực sau ít phút.' },
  { icon: <ShieldCheck size={16} />, title: 'Mật khẩu mới an toàn hơn', text: 'Thanh đo độ mạnh giúp bạn tạo mật khẩu khó đoán ngay khi nhập.' },
  { icon: <Mail size={16} />, title: 'Không lộ email của bạn', text: 'Dù email có tồn tại hay không, phản hồi hiển thị luôn giống nhau.' },
]

export default function ForgotPassword() {
  const [form, setForm] = useState({ email: '', code: '', new_password: '' })
  const [step, setStep] = useState('request')
  const [resendSeconds, setResendSeconds] = useState(0)
  const [info, setInfo] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [shaking, setShaking] = useState(false)

  useEffect(() => {
    if (!resendSeconds) return undefined
    const timer = window.setInterval(() => {
      setResendSeconds(seconds => Math.max(seconds - 1, 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [resendSeconds])

  const fail = message => {
    setError(message)
    setShaking(true)
    window.setTimeout(() => setShaking(false), 620)
  }

  const requestCode = async event => {
    event.preventDefault()
    setError('')
    setSaving(true)
    try {
      await api.forgotPassword(form.email.trim())
      setInfo('Nếu email tồn tại trong AI FLOWER, mã khôi phục đã được gửi tới hộp thư của bạn.')
      setStep('reset')
      setResendSeconds(RESEND_SECONDS)
    } catch (requestError) {
      fail(authMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const resend = async () => {
    setError('')
    setSaving(true)
    try {
      await api.forgotPassword(form.email.trim())
      setResendSeconds(RESEND_SECONDS)
    } catch (requestError) {
      fail(authMessage(requestError))
    } finally {
      setSaving(false)
    }
  }

  const reset = async rawCode => {
    const code = String(rawCode ?? form.code).replace(/\D/g, '')
    if (code.length !== 6) {
      fail('Vui lòng nhập đủ 6 chữ số của mã khôi phục.')
      return
    }
    if (form.new_password.length < 6) {
      fail('Mật khẩu mới cần có ít nhất 6 ký tự.')
      return
    }
    setError('')
    setSaving(true)
    try {
      await api.resetPassword({ email: form.email.trim(), code, new_password: form.new_password })
      setStep('done')
    } catch (resetError) {
      fail(authMessage(resetError))
    } finally {
      setSaving(false)
    }
  }

  return <AuthShell
    badge="KHÔI PHỤC TÀI KHOẢN"
    title="Lấy lại quyền truy cập chỉ trong vài bước."
    text="AI FLOWER gửi mã OTP 6 số tới email đã đăng ký để bạn đặt lại mật khẩu an toàn và tiếp tục theo dõi đơn hoa."
    points={POINTS}
    quote={{ text: 'Quên mật khẩu mà vẫn lấy lại tài khoản trong chưa đầy một phút.', author: 'Minh Quân · Cầu Giấy, Hà Nội' }}
  >
    <div className={`authCard${shaking ? ' isShaking' : ''}`}>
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
          {step === 'request' ? <form className="authForm" onSubmit={requestCode}>
            <AuthField
              label="Email"
              icon={<Mail size={16} />}
              type="email"
              value={form.email}
              onChange={event => setForm(current => ({ ...current, email: event.target.value }))}
              required
              autoComplete="email"
              hint="Mã OTP sẽ được gửi tới hộp thư này."
            />
            {error && <div className="authNotice">{error}</div>}
            <button className="authSubmit" disabled={saving}>
              {saving ? <Loader2 size={16} className="authSpin" /> : <KeyRound size={16} />}
              <span>{saving ? 'Đang gửi mã...' : 'Gửi mã OTP khôi phục'}</span>
            </button>
          </form> : <form className="authForm" onSubmit={event => { event.preventDefault(); reset() }}>
            <div className="authChip">
              <Mail size={13} />
              <span>Mã đã gửi tới <b>{form.email}</b></span>
              <button type="button" onClick={() => { setStep('request'); setForm(current => ({ ...current, code: '' })); setError(''); setInfo('') }}>Đổi</button>
            </div>
            <OtpInput
              value={form.code}
              onChange={value => setForm(current => ({ ...current, code: value }))}
              disabled={saving}
              invalid={Boolean(error)}
            />
            <PasswordField
              label="Mật khẩu mới"
              icon={<ShieldCheck size={16} />}
              value={form.new_password}
              onChange={event => setForm(current => ({ ...current, new_password: event.target.value }))}
              minLength="6"
              required
              autoComplete="new-password"
              showStrength
            />
            {info && <div className="authNotice isInfo">{info}</div>}
            {error && <div className="authNotice">{error}</div>}
            <div className="otpMeta">
              <span className="otpCountdown">
                <span className="otpRing" style={{ '--pct': `${Math.round((resendSeconds / RESEND_SECONDS) * 100)}%` }} aria-hidden="true"><span>{resendSeconds}</span></span>
                {resendSeconds > 0 ? 'Có thể gửi lại mã sau' : 'Chưa nhận được mã?'}
              </span>
              <button type="button" className="authLink" disabled={resendSeconds > 0 || saving} onClick={resend}>Gửi lại mã OTP</button>
            </div>
            <button className="authSubmit" disabled={saving}>
              {saving ? <Loader2 size={16} className="authSpin" /> : <ShieldCheck size={16} />}
              <span>{saving ? 'Đang cập nhật...' : 'Đặt lại mật khẩu'}</span>
            </button>
            <button type="button" className="authGhost" disabled={saving} onClick={() => { setStep('request'); setError(''); setInfo('') }}>
              <ArrowLeft size={14} /> Quay lại bước nhập email
            </button>
          </form>}
        </div>
        <p className="authFoot">Nhớ ra mật khẩu rồi? <Link className="authLink" to="/login">Đăng nhập</Link></p>
      </>}
    </div>
  </AuthShell>
}

