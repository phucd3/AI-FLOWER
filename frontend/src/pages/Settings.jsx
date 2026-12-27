import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { KeyRound, LogOut, MapPin, Save, ShieldCheck, UserRound, Plus, Pencil, Trash2, X } from 'lucide-react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import ContactFieldError, { contactError } from '../components/ContactFieldError'
import { deliveryInputError } from '../utils/businessInput'
import { useStore } from '../context/StoreContext'
import { changedPasswordError, confirmationError, PASSWORD_POLICY_HINT } from '../utils/passwordPolicy'
import { cities } from '../data/locations'
import { maskEmail, maskPhone } from '../utils/privacy'
import { SocialConnections } from '../components/SocialAuth'
import CommercialLocationPicker from '../components/CommercialLocationPicker'
import AccountNotifications from '../components/AccountNotifications'
import { deliveryAddressDraft, deliveryAddressForStorage, formatDeliveryAddress } from '../utils/deliveryAddress'

const blankAddress = () => ({ recipient_name: '', recipient_phone: '', city: '', district: '', address: '', note: '', is_default: false })
const blankPassword = () => ({ current_password: '', new_password: '', confirm_password: '' })

export default function Settings() {
  const { user, updateProfile, changePassword, logout, storefrontMode, storefrontModeStatus } = useStore()
  const navigate = useNavigate()
  const [name, setName] = useState(user?.full_name || '')
  const [profileSaving, setProfileSaving] = useState(false)
  const [profileMessage, setProfileMessage] = useState('')
  const [profileError, setProfileError] = useState('')
  const [password, setPassword] = useState(blankPassword)
  const [passwordSaving, setPasswordSaving] = useState(false)
  const [passwordMessage, setPasswordMessage] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const passwordPending = useRef(false)
  const nextPasswordError = changedPasswordError(password.current_password, password.new_password, COMMERCIAL_LIVE)
  const confirmPasswordError = confirmationError(password.new_password, password.confirm_password)
  const [addresses, setAddresses] = useState([])
  const [address, setAddress] = useState(null)
  const [addressesLoading, setAddressesLoading] = useState(true)
  const [addressesError, setAddressesError] = useState('')
  const [addressSaving, setAddressSaving] = useState(false)
  const [addressLookupPending, setAddressLookupPending] = useState(false)
  const [addressMessage, setAddressMessage] = useState('')
  const [addressError, setAddressError] = useState('')
  const [deletingId, setDeletingId] = useState(null)

  const dirty = name !== (user?.full_name || '') || Boolean(address) || Object.values(password).some(Boolean)
  useEffect(() => {
    const onBeforeUnload = event => {
      if (!dirty) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const loadAddresses = async () => {
    setAddressesLoading(true)
    setAddressesError('')
    try { setAddresses(await api.addresses()) }
    catch (error) { setAddressesError(error.message || 'Không tải được sổ địa chỉ.') }
    finally { setAddressesLoading(false) }
  }
  useEffect(() => { loadAddresses() }, [])

  const defaultAddress = useMemo(() => addresses.find(item => item.is_default) || addresses[0], [addresses])

  const saveProfile = async event => {
    event.preventDefault()
    setProfileError(''); setProfileMessage('')
    if (contactError('name', name)) return
    if (name.trim().length < 2) { setProfileError('Họ tên cần có ít nhất 2 ký tự.'); return }
    setProfileSaving(true)
    try {
      const updated = await updateProfile({ full_name: name.trim() })
      setName(updated.full_name)
      setProfileMessage('Thông tin cá nhân đã được lưu.')
    } catch (error) { setProfileError(error.message || 'Không thể lưu thông tin.') }
    finally { setProfileSaving(false) }
  }

  const savePassword = async event => {
    event.preventDefault()
    setPasswordError(''); setPasswordMessage('')
    if (passwordPending.current) return
    if (nextPasswordError || confirmPasswordError) {
      if (!COMMERCIAL_LIVE) setPasswordError(nextPasswordError || confirmPasswordError)
      return
    }
    passwordPending.current = true
    setPasswordSaving(true)
    try {
      await changePassword(password)
      setPassword(blankPassword())
      setShowPassword(false)
      setPasswordMessage('Mật khẩu đã được cập nhật.')
    } catch (error) { setPasswordError(error.message || 'Không thể cập nhật mật khẩu.') }
    finally { passwordPending.current = false; setPasswordSaving(false) }
  }

  const saveAddress = async event => {
    event.preventDefault()
    if (!address || addressLookupPending) return
    if (contactError('name', address.recipient_name) || contactError('phone', address.recipient_phone)) return
    if (address.location_verification_token && !address.location_verification_confirmed) {
      setAddressError('Hãy xác nhận ghim trên bản đồ khớp với địa chỉ trước khi lưu.')
      return
    }
    const hasLatitude = COMMERCIAL_LIVE && address.latitude != null && address.latitude !== ''
    const hasLongitude = COMMERCIAL_LIVE && address.longitude != null && address.longitude !== ''
    if (hasLatitude !== hasLongitude) {
      setAddressError('Hãy chọn lại điểm giao trên bản đồ.')
      return
    }
    setAddressError(''); setAddressMessage(''); setAddressSaving(true)
    try {
      const { recipient_name, recipient_phone, city, district, note, is_default } = address
      const payload = { recipient_name, recipient_phone, city, district, note, is_default, address: COMMERCIAL_LIVE ? deliveryAddressForStorage(address) : address.address,
        latitude: hasLatitude ? address.latitude : null, longitude: hasLongitude ? address.longitude : null,
        location_verification_confirmed: Boolean(address.location_verification_confirmed) }
      if (address.location_verification_token) payload.location_verification_token = address.location_verification_token
      const issue = deliveryInputError(payload)
      if (issue) { setAddressError(issue); return }
      const saved = address.id ? await api.updateAddress(address.id, payload) : await api.createAddress(payload)
      setAddress(null)
      setAddressMessage(saved.routing_verified
        ? saved.routing_verification_source === 'OWNER_CONFIRMED'
          ? 'Đã lưu địa chỉ do bạn xác nhận. Điều kiện giao hàng được kiểm tra khi đặt đơn.'
          : 'Đã lưu địa chỉ có bằng chứng xác minh vị trí.'
        : saved.location_review_required
          ? 'Địa chỉ đã lưu; Admin đang cần rà soát vị trí này.'
          : 'Đã lưu địa chỉ. Hãy xác nhận ghim để sử dụng tính phí giao hàng.')
      await loadAddresses()
    } catch (error) { setAddressError(error.message || 'Không thể lưu địa chỉ.') }
    finally { setAddressSaving(false) }
  }

  const changeAddressLocation = (patch) => {
    setAddress(current => ({ ...current, ...patch, latitude: '', longitude: '', location_verification_token: '',
      location_verification_confirmed: false }))
  }

  const deleteAddress = async item => {
    if (!window.confirm(`Xóa địa chỉ “${item.address}”?`)) return
    setDeletingId(item.id); setAddressError(''); setAddressMessage('')
    try { await api.deleteAddress(item.id); await loadAddresses(); setAddressMessage('Địa chỉ đã được xóa.') }
    catch (error) { setAddressError(error.message || 'Không thể xóa địa chỉ.') }
    finally { setDeletingId(null) }
  }

  const signOut = async () => {
    if (dirty && !window.confirm('Bạn có thay đổi chưa lưu. Đăng xuất và bỏ các thay đổi này?')) return
    if (await logout()) navigate('/login', { replace: true })
  }

  return <main className="page settingsPage">
    <div className="settingsHero">
      <div><span className="eyebrow">TÀI KHOẢN AI FLOWER</span><h1>Cài đặt</h1><p>Quản lý hồ sơ, bảo mật và địa chỉ giao hoa của bạn.</p></div>
      <div className="settingsAccount"><span className="settingsAvatar"><UserRound size={23}/></span><div><b>{user?.full_name}</b><span>{user?.email ? maskEmail(user.email) : ''}</span></div><span className="settingsRole">{user?.role === 'CUSTOMER' ? 'Khách hàng' : user?.role}</span></div>
    </div>

    <nav className="settingsNav" aria-label="Mục cài đặt">
      <a href="#account"><UserRound size={16}/> Tài khoản</a><a href="#security"><KeyRound size={16}/> Bảo mật</a><a href="#addresses"><MapPin size={16}/> Sổ địa chỉ</a>
    </nav>

    <section id="account" className="settingsSection dataCard">
      <div className="settingsSectionHeading"><span className="settingsSectionIcon"><UserRound size={18}/></span><div><h2>Thông tin cá nhân</h2><p>Cập nhật họ tên dùng trong đơn hàng và tài khoản.</p></div></div>
      <form className="settingsForm" onSubmit={saveProfile}>
        <label>Họ và tên<input autoComplete="name" value={name} maxLength={120} onChange={event => setName(event.target.value)} required minLength={2}/><ContactFieldError value={name}/></label>
        <label>Email đăng nhập<input value={user?.email ? maskEmail(user.email) : ''} readOnly aria-describedby="email-readonly-note"/><small id="email-readonly-note">Email đã được che để bảo vệ thông tin tài khoản.</small></label>
        <label>Vai trò<input value={user?.role === 'CUSTOMER' ? 'Khách hàng' : user?.role || ''} readOnly/><small>Vai trò và quyền truy cập do hệ thống quản lý.</small></label>
        <label>Số điện thoại chính<input value={defaultAddress?.recipient_phone ? maskPhone(defaultAddress.recipient_phone) : 'Chưa có số điện thoại trong sổ địa chỉ'} readOnly/><small>Số điện thoại đã được che; sửa trong địa chỉ giao hàng bên dưới.</small></label>
        {profileError && <div className="formError" role="alert">{profileError}</div>}{profileMessage && <div className="settingsSuccess" role="status"><ShieldCheck size={15}/>{profileMessage}</div>}
        <div className="settingsActions"><button className="primary" disabled={profileSaving || name.trim() === (user?.full_name || '')}>{profileSaving ? 'Đang lưu…' : <><Save size={15}/> Lưu thông tin</>}</button></div>
      </form>
    </section>

    <section id="security" className="settingsSection dataCard">
      <div className="settingsSectionHeading"><span className="settingsSectionIcon"><KeyRound size={18}/></span><div><h2>Mật khẩu & bảo mật</h2><p>Đổi mật khẩu bằng cách xác nhận mật khẩu hiện tại.</p></div></div>
      <form className="settingsForm settingsPasswordForm" onSubmit={savePassword}>
        <label>Mật khẩu hiện tại<input type={showPassword ? 'text' : 'password'} autoComplete="current-password" minLength={6} required disabled={passwordSaving} value={password.current_password} onChange={event => setPassword(current => ({ ...current, current_password: event.target.value }))}/></label>
        <label>Mật khẩu mới<input type={showPassword ? 'text' : 'password'} autoComplete="new-password" minLength={COMMERCIAL_LIVE ? undefined : 6} required disabled={passwordSaving} value={password.new_password} onChange={event => setPassword(current => ({ ...current, new_password: event.target.value }))}
          aria-describedby="settings-password-hint" aria-invalid={Boolean(COMMERCIAL_LIVE && password.new_password && nextPasswordError)}/>
          <small id="settings-password-hint">{COMMERCIAL_LIVE ? PASSWORD_POLICY_HINT : 'Ít nhất 6 ký tự.'}</small>
          {COMMERCIAL_LIVE && password.new_password && nextPasswordError && <small className="formError" role="alert">{nextPasswordError}</small>}
        </label>
        <label>Xác nhận mật khẩu<input type={showPassword ? 'text' : 'password'} autoComplete="new-password" required disabled={passwordSaving} value={password.confirm_password} onChange={event => setPassword(current => ({ ...current, confirm_password: event.target.value }))}
          aria-invalid={Boolean(COMMERCIAL_LIVE && password.confirm_password && confirmPasswordError)}/>
          {COMMERCIAL_LIVE && password.confirm_password && confirmPasswordError && <small className="formError" role="alert">{confirmPasswordError}</small>}
        </label>
        <label className="settingsCheck"><input type="checkbox" checked={showPassword} onChange={event => setShowPassword(event.target.checked)}/> Hiện mật khẩu khi nhập</label>
        {passwordError && <div className="formError" role="alert">{passwordError}</div>}{passwordMessage && <div className="settingsSuccess" role="status"><ShieldCheck size={15}/>{passwordMessage}</div>}
        <div className="settingsActions"><button className="primary" disabled={passwordSaving || !password.current_password || !password.new_password || !password.confirm_password}>{passwordSaving ? 'Đang cập nhật…' : <><KeyRound size={15}/> Đổi mật khẩu</>}</button></div>
      </form>
    </section>

    <SocialConnections />
    {COMMERCIAL_LIVE && <AccountNotifications key={user?.id}/>}
    <section id="addresses" className="settingsSection dataCard">
      <div className="settingsSectionHeading"><span className="settingsSectionIcon"><MapPin size={18}/></span><div><h2>Sổ địa chỉ</h2><p>Địa chỉ được lưu riêng cho tài khoản này và có thể chọn khi thanh toán.</p></div><button className="secondary" type="button" onClick={() => { setAddress(blankAddress()); setAddressError('') }}><Plus size={15}/> Thêm địa chỉ</button></div>
      {addressMessage && <div className="settingsSuccess" role="status"><ShieldCheck size={15}/>{addressMessage}</div>}{addressError && <div className="formError" role="alert">{addressError}</div>}
      {addressesLoading ? <div className="settingsLoading" role="status">Đang tải địa chỉ…</div> : addressesError ? <div className="formError" role="alert">{addressesError}<button className="ghost" type="button" onClick={loadAddresses}>Thử lại</button></div> : addresses.length === 0 ? <div className="settingsEmpty"><MapPin size={22}/><b>Chưa có địa chỉ giao hàng</b><span>Thêm địa chỉ để dùng lại nhanh ở bước thanh toán.</span><button type="button" className="secondary" onClick={() => setAddress(blankAddress())}><Plus size={15}/> Thêm địa chỉ</button></div> : <div className="settingsAddressList">{addresses.map(item => <article className="settingsAddress" key={item.id}>
        <div><b>{item.recipient_name}</b>{item.is_default && <span className="settingsDefault">Mặc định</span>}<p>{maskPhone(item.recipient_phone)}</p><span>{COMMERCIAL_LIVE ? formatDeliveryAddress(item.address, item.district, item.city) : `${item.address}${item.district ? `, ${item.district}` : ''}${item.city ? `, ${item.city}` : ''}`}</span>{item.note && <small>Ghi chú: {item.note}</small>}</div>
        <div className="settingsAddressActions"><button className="ghost" type="button" onClick={() => { setAddress(COMMERCIAL_LIVE ? deliveryAddressDraft(item) : { ...item }); setAddressError('') }}><Pencil size={14}/> Sửa</button><button className="ghostDanger" type="button" disabled={deletingId === item.id} onClick={() => deleteAddress(item)}><Trash2 size={14}/> {deletingId === item.id ? 'Đang xóa…' : 'Xóa'}</button></div>
      </article>)}</div>}
      {address && <form className="settingsAddressEditor" onSubmit={saveAddress}>
        <div className="settingsAddressEditorHead"><b>{address.id ? 'Sửa địa chỉ' : 'Địa chỉ mới'}</b><button type="button" className="iconBtn" aria-label="Đóng biểu mẫu" onClick={() => setAddress(null)}><X size={17}/></button></div>
        <div className="settingsForm addressFormGrid">
          <label>Người nhận<input value={address.recipient_name} maxLength={120} required minLength={2} onChange={event => setAddress(current => ({ ...current, recipient_name: event.target.value }))}/><ContactFieldError value={address.recipient_name}/></label>
          <label>Số điện thoại<input type="tel" value={address.recipient_phone} maxLength={30} minLength={8} required onChange={event => setAddress(current => ({ ...current, recipient_phone: event.target.value }))}/><ContactFieldError kind="phone" value={address.recipient_phone}/></label>
          <label>Tỉnh / thành phố<select value={address.city || ''} onChange={event => changeAddressLocation({ city: event.target.value, district: '' })}><option value="">Chọn tỉnh/thành</option>{(COMMERCIAL_LIVE && address.city && !cities.includes(address.city) ? [...cities, address.city] : cities).map(city => <option key={city}>{city}</option>)}</select></label>
          <label>Quận / huyện<input value={address.district || ''} maxLength={100} onChange={event => changeAddressLocation({ district: event.target.value })}/></label>
          {COMMERCIAL_LIVE ? <div className="settingsWide">
            <CommercialLocationPicker ownerConfirmationAllowed={storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)} key={address.id || 'new'} address={address.address} ward={address.ward} city={address.city}
              district={address.district} latitude={address.latitude} longitude={address.longitude}
              locationVerificationToken={address.location_verification_token || ''}
              locationVerificationConfirmed={Boolean(address.location_verification_confirmed)}
              locationVerificationSource={address.verification_source || address.routing_verification_source}
              onInvalidateLocation={() => setAddress(current => ({ ...current, location_verification_token: '', location_verification_confirmed: false }))}
              onConfirmLocation={confirmed => setAddress(current => ({ ...current, location_verification_confirmed: confirmed }))}
              onLookupPending={setAddressLookupPending}
              disabled={addressSaving}
              onChangeAddress={value => setAddress(current => ({ ...current, address: value, location_verification_confirmed: false }))}
              onChangeWard={ward => setAddress(current => ({ ...current, ward, location_verification_confirmed: false }))}
              onPickPlace={place => setAddress(current => ({ ...current, ...place, location_verification_confirmed: false }))}
              onPin={point => setAddress(current => ({ ...current, ...point, location_verification_token: '', location_verification_confirmed: false }))}/>
          </div> : <label className="settingsWide">Địa chỉ chi tiết<input value={address.address} maxLength={255} required minLength={5} onChange={event => changeAddressLocation({ address: event.target.value })}/></label>}
          <label className="settingsWide">Ghi chú<textarea rows="2" maxLength={2000} value={address.note || ''} onChange={event => setAddress(current => ({ ...current, note: event.target.value }))}/></label>
          <label className="settingsCheck settingsWide"><input type="checkbox" checked={Boolean(address.is_default)} onChange={event => setAddress(current => ({ ...current, is_default: event.target.checked }))}/> Đặt làm địa chỉ mặc định</label>
        </div>
        {!COMMERCIAL_LIVE && <p className="settingsLocationNote">Vị trí bản đồ chưa được xác minh. Địa chỉ này không gán tọa độ tự động.</p>}
        {addressError && <div className="formError" role="alert">{addressError}</div>}
        <div className="settingsActions"><button type="button" className="ghost" onClick={() => setAddress(null)}>Hủy</button><button className="primary" disabled={addressSaving || addressLookupPending}>{addressSaving ? 'Đang lưu…' : <><Save size={15}/> Lưu địa chỉ</>}</button></div>
      </form>}
    </section>

    <section className="settingsSignout"><div><b>Phiên đăng nhập</b><span>Đăng xuất và kết thúc các phiên hiện tại của tài khoản.</span></div><button className="ghostDanger" type="button" onClick={signOut}><LogOut size={15}/> Đăng xuất</button></section>
  </main>
}
