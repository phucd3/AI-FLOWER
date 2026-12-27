import PaymentAvailabilityNotice from '../components/PaymentAvailabilityNotice'
import FinanceW04 from '../components/FinanceW04'
import { acknowledgeFinanceIntent, financeIntentSlot, submitFinanceIntent } from '../services/financeIntent'
import React, { useState, useEffect, useRef } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowUpRight, CreditCard, History, Plus, Shield, Wallet as WalletIcon, X, Zap } from 'lucide-react';
import { api, COMMERCIAL_LIVE, FINANCE_W04_TEST } from '../services/api';
import { useStore } from '../context/StoreContext';
import { maskEmail } from '../utils/privacy';
import { businessNumber } from '../utils/businessInput';
import { qrSvgPath } from '../utils/qrSvg'
import { vietnamDateTime } from '../utils/vietnamTime'
import PayOSPaymentDetails from '../components/PayOSPaymentDetails';
import { financialActionsAvailable } from '../utils/operationalMode';

function money(n) { return Number(n || 0).toLocaleString('vi-VN') + ' đ'; }

const TX_LABEL = { TOPUP: '+ NẠP TIỀN', REFUND: '+ HOÀN TIỀN', PAYMENT: '- THANH TOÁN' };
const TX_STATUS = {
  PENDING: 'Đang chờ', SUCCESS: 'Thành công', COMPLETED: 'Thành công',
  FAILED: 'Thất bại', CANCELLED: 'Đã hủy', EXPIRED: 'Đã hết hạn',
};
const QUICK_AMOUNTS = [50000, 100000, 200000, 500000];
const MIN_TOPUP = 10000;
const MAX_TOPUP = 5000000;
const TX_COLOR = {
  TOPUP: { bg: '#f0fff4', color: '#276749', badgeBg: '#c6f6d5', badgeColor: '#22543d' },
  REFUND: { bg: '#ebf8ff', color: '#2b6cb0', badgeBg: '#bee3f8', badgeColor: '#2b6cb0' },
  PAYMENT: { bg: '#fff5f5', color: '#c53030', badgeBg: '#fed7d7', badgeColor: '#9b2c2c' },
};
const FUNDING_LABELS = {
  UNKNOWN: 'Đang kiểm tra link payOS', PENDING: 'Đang chờ thanh toán',
  PAID: 'Đã nạp vào ví', FAILED: 'Giao dịch thất bại', CANCELLED: 'Giao dịch đã hủy',
  EXPIRED: 'Link thanh toán đã hết hạn', REVIEW: 'Cần đối soát giao dịch',
};

export function WalletFundingStatus({ funding, busy, onCheck }) {
  const { storefrontMode, storefrontModeStatus } = useStore();
  const actionsAllowed = financialActionsAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus);
  const label = funding.requires_review ? FUNDING_LABELS.REVIEW : FUNDING_LABELS[funding.status];
  const qr = funding.qr_payload ? qrSvgPath(funding.qr_payload) : null;
  const checkable = funding.status === 'PENDING' || funding.status === 'UNKNOWN' || funding.requires_review;
  return (
    <section className="walletFundingStatus" aria-label="Giao dịch nạp ví qua payOS">
      <div className="walletFundingHeading">
        <div>
          <h2>Nạp ví qua payOS</h2>
          <p role="status">{label} · {money(funding.amount_vnd)}</p>
        </div>
        {checkable && actionsAllowed && <button type="button" className="secondary smallBtn" disabled={busy} onClick={onCheck}>
          {busy ? 'Đang kiểm tra…' : 'Kiểm tra thanh toán'}
        </button>}
      </div>
      {actionsAllowed && funding.checkout_url && <div className="walletFundingPay">
        {qr && <svg viewBox={`0 0 ${qr.viewBoxSize} ${qr.viewBoxSize}`} role="img" aria-label="Mã VietQR nạp ví" shapeRendering="crispEdges">
          <rect width={qr.viewBoxSize} height={qr.viewBoxSize} fill="#fff" />
          <path d={qr.path} fill="#000" />
        </svg>}
        <div>
          <p>Quét mã bằng ứng dụng ngân hàng hoặc mở trang payOS để thanh toán.</p>
          <a className="primary" href={funding.checkout_url}>Mở payOS</a>
        </div>
      </div>}
      <PayOSPaymentDetails key={funding.id} payment={funding} />
      {funding.requires_review && <p>Nếu ngân hàng đã trừ tiền, dùng mã tham chiếu để liên hệ hỗ trợ.</p>}
      <small>Mã tham chiếu {funding.id}</small>
    </section>
  );
}

export default function Wallet() {
  const { user, storefrontMode, storefrontModeStatus } = useStore();
  const actionsAllowed = financialActionsAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus);
  const [searchParams] = useSearchParams();
  const [wallet, setWallet] = useState(null);
  const [transactions, setTransactions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [showTopup, setShowTopup] = useState(false);
  const [topupAmount, setTopupAmount] = useState('100000');
  const [topupNote, setTopupNote] = useState('Nạp tiền vào ví (Demo)');
  const [busy, setBusy] = useState(false);
  const [fundingOptions, setFundingOptions] = useState(null);
  const [checkingFunding, setCheckingFunding] = useState(false);
  const checkedReturn = useRef(null);
  const pendingTopup = useRef(null);
  const submittingTopup = useRef(false);
  const topupDialog = useRef(null);
  const demoTopup = (import.meta.env.DEV || import.meta.env.MODE === 'demo' || import.meta.env.VITE_ACADEMIC_DEMO === 'true') && wallet?.demo_topup_enabled === true;
  const liveTopup = COMMERCIAL_LIVE && actionsAllowed && fundingOptions?.available === true;
  const firstFunding = FINANCE_W04_TEST && wallet?.id === null;
  const activeFunding = fundingOptions?.fundings.find(funding => funding.requires_review || ['UNKNOWN', 'PENDING', 'REVIEW'].includes(funding.status));
  useEffect(() => {
    if (user && fundingOptions) for (const row of fundingOptions.fundings) {
      acknowledgeFinanceIntent(financeIntentSlot(user.id, 'wallet-funding'), row.request_key)
    }
  }, [user, fundingOptions])
  const returnId = searchParams.get('funding');
  const returnedFunding = fundingOptions?.fundings.find(funding => funding.id === returnId);
  const displayedFunding = activeFunding || returnedFunding;
  const minTopup = COMMERCIAL_LIVE ? fundingOptions?.minimum_vnd : MIN_TOPUP;
  const maxTopup = COMMERCIAL_LIVE ? fundingOptions?.maximum_vnd : MAX_TOPUP;
  const parsedAmount = Number.isSafeInteger(minTopup) && Number.isSafeInteger(maxTopup)
    ? businessNumber(topupAmount, { minimum: minTopup, maximum: maxTopup }) : null;
  const amount = parsedAmount?.number;
  const validAmount = parsedAmount !== null;

  useEffect(() => {
    if (showTopup && topupDialog.current && !topupDialog.current.open) topupDialog.current.showModal();
  }, [showTopup]);

  const closeTopup = () => {
    topupDialog.current?.close();
    setShowTopup(false);
  };
  const loadData = async () => {
    try {
      setLoading(true); setLoadError('');
      const [w, txs] = await Promise.all([api.getMyWallet(), api.getWalletTransactions()]);
      setWallet(w); setTransactions(txs);
    } catch { setLoadError('Không thể tải thông tin ví và lịch sử giao dịch.'); }
    finally { setLoading(false); }
  };

  useEffect(() => { if (user) loadData(); }, [user]);
  const loadFundings = async () => setFundingOptions(await api.walletFundings());
  useEffect(() => {
    if (COMMERCIAL_LIVE && user?.role === 'CUSTOMER') loadFundings().catch(() => setError('Không thể tải thông tin nạp ví.'));
  }, [user]);

  const checkFunding = async id => {
    if (!actionsAllowed) return;
    setCheckingFunding(true); setError('');
    try {
      const result = await api.reconcileWalletFunding(id);
      await loadFundings();
      if (result.status === 'PAID') {
        setSuccess(`Đã nạp ${money(result.amount_vnd)} vào ví AI FLOWER.`);
        await loadData();
      }
    } catch (err) {
      setError(err.message || 'Chưa xác nhận được giao dịch nạp.');
    } finally { setCheckingFunding(false); }
  };

  useEffect(() => {
    if (!actionsAllowed || !returnedFunding || returnedFunding.status === 'PAID' || checkedReturn.current === returnedFunding.id) return;
    checkedReturn.current = returnedFunding.id;
    checkFunding(returnedFunding.id);
  }, [returnedFunding, actionsAllowed]);

  const handleTopup = async (e) => {
    e.preventDefault();
    if ((!demoTopup && !liveTopup) || submittingTopup.current || !validAmount) return;
    submittingTopup.current = true;
    try {
      setBusy(true); setError(''); setSuccess('');
      const description = liveTopup ? 'payOS' : topupNote || 'Nạp tiền vào ví (Demo)';
      if (pendingTopup.current?.amount !== amount || pendingTopup.current?.description !== description || pendingTopup.current?.userId !== user.id) {
        const key = liveTopup ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)),
          byte => byte.toString(16).padStart(2, '0')).join('');
        pendingTopup.current = { amount, description, userId: user.id, key };
      }
      if (liveTopup) {
        const funding = await submitFinanceIntent(financeIntentSlot(user.id, 'wallet-funding'), amount,
          key => api.createWalletFunding({ amount, idempotency_key: key }));
        setFundingOptions(previous => ({
          ...previous, fundings: [funding, ...previous.fundings.filter(entry => entry.id !== funding.id)],
        }));
        closeTopup();
        pendingTopup.current = null;
        loadFundings().catch(() => {});
        return;
      }
      await api.topupWallet({ amount, description, idempotency_key: pendingTopup.current.key });
      pendingTopup.current = null;
      setSuccess(`Đã nạp ${money(amount)} vào ví demo.`);
      closeTopup();
      await loadData();
    } catch (err) { setError(err.message || 'Nạp tiền thất bại'); }
    finally { submittingTopup.current = false; setBusy(false); }
  };

  if (!user) {
    return (
      <main className="page walletPage" style={{ background: 'var(--c-canvas)' }}>
      <PaymentAvailabilityNotice />
        <div style={{ maxWidth: 480, margin: '80px auto', padding: '0 24px', textAlign: 'center' }}>
          <WalletIcon size={56} style={{ color: 'var(--c-primary)', marginBottom: 16 }} />
          <h2 style={{ fontFamily: 'var(--font-display)', color: 'var(--c-botanical)', marginBottom: 8 }}>Bạn cần đăng nhập</h2>
          <p style={{ color: 'var(--c-muted)', marginBottom: 24 }}>Đăng nhập để xem và quản lý ví của bạn.</p>
          <Link className="primary" to="/login">Đăng nhập</Link>
        </div>
      </main>
    );
  }

  return (
    <main className="page walletPage" style={{ background: 'var(--c-canvas)' }}>
      <PaymentAvailabilityNotice />
      <div style={{ maxWidth: 1100, margin: '0 auto', padding: '40px 24px' }}>

        {/* Header */}
        <div className="walletHeading">
          <div>
            <span style={{ display: 'block', fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700, marginBottom: 4 }}>VÍ ĐIỆN TỬ</span>
            <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(2rem, 4vw, 2.8rem)', color: 'var(--c-botanical)', margin: 0 }}>Ví AI FLOWER</h1>
            <p style={{ color: 'var(--c-muted)', marginTop: 6 }}>{COMMERCIAL_LIVE ? 'Dùng số dư để thanh toán đơn đủ điều kiện và nhận các khoản hoàn về ví.' : 'Thanh toán tức thì và nhận hoàn tiền tự động khi hủy đơn hàng.'}</p>
          </div>
          <div className="walletHeadingActions">
          <a className="ghost" href="#wallet-history"><History size={16} /> Lịch sử giao dịch</a>
          {(!COMMERCIAL_LIVE || (liveTopup && (wallet?.is_active || firstFunding) && !activeFunding)) && <button type="button" onClick={() => { setShowTopup(true); setError(''); setSuccess(''); }}
            style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '12px 20px', borderRadius: 12, border: 'none', background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', color: '#fff', fontWeight: 700, cursor: 'pointer', fontSize: '0.9rem', boxShadow: '0 4px 16px rgba(30,57,42,0.25)', transition: 'all 0.2s', whiteSpace: 'nowrap' }}>
            <Plus size={18} /> {liveTopup ? 'Nạp tiền' : demoTopup ? 'Nạp tiền demo' : 'Xem trước nạp tiền'}
          </button>}
          {COMMERCIAL_LIVE && fundingOptions && !fundingOptions.available && !activeFunding && (
            <span className="walletFundingUnavailable">Nạp qua payOS chưa mở cho tài khoản này.</span>
          )}
          </div>
        </div>

        {/* Alerts */}
        {loadError && <div className="settingsNotice" role="alert">
          <span>{loadError}</span>
          <button type="button" className="secondary smallBtn" onClick={loadData}>Tải lại thông tin ví</button>
        </div>}
        {error && (
          <div role="alert" style={{ padding: '12px 16px', background: '#fff5f5', border: '1px solid #fed7d7', borderRadius: 10, color: '#c53030', marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: '0.9rem' }}>
            {error}
            <button type="button" aria-label="Đóng thông báo" onClick={() => setError('')} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#c53030' }}><X size={16}/></button>
          </div>
        )}
        {success && (
          <div role="status" style={{ padding: '12px 16px', background: '#f0fff4', border: '1px solid #9ae6b4', borderRadius: 10, color: '#276749', marginBottom: 16, fontSize: '0.9rem', fontWeight: 600 }}>
            ✓ {success}
          </div>
        )}

        {COMMERCIAL_LIVE && Number(fundingOptions?.pending_vnd) > 0 && (
          <p role="status">Tiền nạp đang chờ xác nhận {money(fundingOptions.pending_vnd)}. Khoản này chưa khả dụng để thanh toán.</p>
        )}

        {/* Cards */}
        <div className="walletOverview">
          {/* Balance Card */}
          <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, #2f5a45 50%, var(--c-sage) 100%)', borderRadius: 'var(--r-xl)', padding: '32px', boxShadow: '0 20px 60px rgba(30,57,42,0.30)', position: 'relative', overflow: 'hidden' }}>
            <div aria-hidden="true" style={{ position: 'absolute', top: -30, right: -30, width: 120, height: 120, borderRadius: '50%', background: 'rgba(255,255,255,0.06)' }} />
            <div aria-hidden="true" style={{ position: 'absolute', bottom: -20, left: -20, width: 90, height: 90, borderRadius: '50%', background: 'rgba(255,255,255,0.04)' }} />
            <div style={{ position: 'relative' }}>
              <div className="walletBalanceHeading">
                <span style={{ fontSize: '0.78rem', textTransform: 'uppercase', letterSpacing: '0.08em', color: 'rgba(255,255,255,0.7)', fontWeight: 600 }}>Số dư khả dụng</span>
                <span style={{ background: 'rgba(255,255,255,0.2)', backdropFilter: 'blur(8px)', padding: '3px 12px', borderRadius: 20, fontSize: '0.72rem', fontWeight: 700, color: '#fff' }}>
                  {loading || loadError || !wallet ? '—' : wallet.is_active ? '● HOẠT ĐỘNG' : firstFunding ? '○ CHƯA KHỞI TẠO' : '○ ĐÃ KHÓA'}
                </span>
              </div>
              <div style={{ fontSize: 'clamp(2rem, 5vw, 3rem)', fontWeight: 800, color: '#fff', letterSpacing: '-0.02em', marginBottom: 16, lineHeight: 1 }}>
                {loading ? '…' : loadError || wallet?.balance == null ? '—' : money(wallet.balance)}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <div style={{ width: 32, height: 32, borderRadius: '50%', background: 'rgba(255,255,255,0.15)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <WalletIcon size={16} style={{ color: '#fff' }} />
                </div>
                <div>
                  <div style={{ color: '#fff', fontWeight: 600, fontSize: '0.88rem' }}>{user.full_name}</div>
                  <div style={{ color: 'rgba(255,255,255,0.65)', fontSize: '0.78rem' }}>{maskEmail(user.email)}</div>
                </div>
              </div>
            </div>
          </div>

          {/* Features card */}
          <div style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: '28px', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', display: 'flex', flexDirection: 'column', gap: 20 }}>
            {[
              { icon: <Zap size={22}/>, t: 'Thanh toán tức thì', s: 'Không cần nhập lại thẻ hay quét mã QR khi đặt hàng.', c: 'var(--c-primary)' },
              { icon: <Shield size={22}/>, t: COMMERCIAL_LIVE ? 'Nhận tiền hoàn' : 'Hoàn tiền tự động', s: COMMERCIAL_LIVE ? 'Kiểm tra khoản hoàn về ví trong lịch sử giao dịch.' : 'Khi đơn hàng bị hủy, số tiền được hoàn ngay lập tức về ví.', c: 'var(--c-sage)' },
              { icon: <History size={22}/>, t: 'Lịch sử minh bạch', s: 'Mọi biến động số dư đều được ghi nhận rõ ràng, dễ tra cứu.', c: '#E6900A' },
            ].map((f, i) => (
              <div key={i} style={{ display: 'flex', gap: 14, alignItems: 'flex-start' }}>
                <div style={{ width: 44, height: 44, borderRadius: 12, background: `${f.c}18`, display: 'flex', alignItems: 'center', justifyContent: 'center', color: f.c, flexShrink: 0 }}>{f.icon}</div>
                <div>
                  <div style={{ fontWeight: 700, fontSize: '0.9rem', color: 'var(--c-text)', marginBottom: 2 }}>{f.t}</div>
                  <div style={{ color: 'var(--c-muted)', fontSize: '0.82rem', lineHeight: 1.5 }}>{f.s}</div>
                </div>
              </div>
            ))}
          </div>
        </div>

        <FinanceW04 role="CUSTOMER" />
        {displayedFunding && <WalletFundingStatus funding={displayedFunding} busy={checkingFunding}
          onCheck={() => checkFunding(displayedFunding.id)} />}

        {/* Transaction History */}
        <section id="wallet-history" className="walletHistory" style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', overflow: 'hidden' }}>
          <div style={{ padding: '24px 28px', borderBottom: '1px solid var(--c-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <span style={{ display: 'block', fontSize: '0.68rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700, marginBottom: 2 }}>LỊCH SỬ</span>
              <h2 style={{ margin: 0, fontSize: '1.2rem', fontFamily: 'var(--font-display)', color: 'var(--c-botanical)' }}>Biến động số dư</h2>
            </div>
            <span style={{ background: 'var(--c-primary-light)', color: 'var(--c-primary)', padding: '4px 14px', borderRadius: 20, fontSize: '0.82rem', fontWeight: 700 }}>
              {loading || loadError ? '—' : `${transactions.length} giao dịch`}
            </span>
          </div>

          {loading ? (
            <div role="status" style={{ padding: '48px', textAlign: 'center', color: 'var(--c-muted)' }}>
              <div style={{ marginBottom: 12 }}>⏳</div>
              <p>Đang tải lịch sử giao dịch...</p>
            </div>
          ) : loadError ? null : transactions.length === 0 ? (
            <div style={{ padding: '64px 24px', textAlign: 'center' }}>
              <CreditCard size={48} style={{ color: 'var(--c-border)', marginBottom: 16 }} />
              <p style={{ color: 'var(--c-muted)', fontSize: '1rem' }}>Chưa có giao dịch nào trong ví.</p>
            </div>
          ) : (
            <div className="walletTableScroll" role="region" tabIndex={0} aria-label="Lịch sử giao dịch ví">
              <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                <thead>
                  <tr style={{ borderBottom: '2px solid var(--c-border)', background: 'var(--c-canvas)' }}>
                    {['Thời gian', 'Loại giao dịch', 'Mô tả', 'Số tiền', 'Số dư sau', 'Trạng thái'].map((h, i) => (
                      <th key={h} style={{ padding: '12px 16px', fontSize: '0.72rem', textTransform: 'uppercase', letterSpacing: '0.06em', fontWeight: 700, color: 'var(--c-muted)', textAlign: i >= 3 ? (i === 5 ? 'center' : 'right') : 'left' }}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {transactions.map((tx, idx) => {
                    const type = tx.tx_type === 'PAYOS_TOPUP' ? 'TOPUP' : tx.tx_type;
                    const isPositive = type === 'TOPUP' || type === 'REFUND';
                    const colors = TX_COLOR[type] || TX_COLOR.PAYMENT;
                    return (
                      <tr key={tx.id} style={{ borderBottom: `1px solid var(--c-border)`, transition: 'background 0.15s', background: idx % 2 === 0 ? 'transparent' : 'rgba(0,0,0,0.01)' }}
                        onMouseEnter={e => e.currentTarget.style.background = 'var(--c-canvas)'}
                        onMouseLeave={e => e.currentTarget.style.background = idx % 2 === 0 ? 'transparent' : 'rgba(0,0,0,0.01)'}>
                        <td style={{ padding: '14px 16px', color: 'var(--c-muted)', fontSize: '0.82rem', whiteSpace: 'nowrap' }}>
                          {vietnamDateTime(tx.created_at)}
                        </td>
                        <td style={{ padding: '14px 16px' }}>
                          <span style={{ display: 'inline-block', padding: '3px 10px', borderRadius: 20, fontSize: '0.72rem', fontWeight: 700, background: colors.badgeBg, color: colors.badgeColor, whiteSpace: 'nowrap' }}>
                            {TX_LABEL[type] || type}
                          </span>
                        </td>
                        <td style={{ padding: '14px 16px' }}>
                          <div style={{ fontWeight: 500, fontSize: '0.88rem', color: 'var(--c-text)' }}>{tx.description || 'Giao dịch ví'}</div>
                          {tx.reference_id && <small style={{ color: 'var(--c-muted)', fontSize: '0.75rem' }}>Tham chiếu: #{tx.reference_id}</small>}
                        </td>
                        <td style={{ padding: '14px 16px', textAlign: 'right', fontWeight: 800, color: isPositive ? '#38a169' : '#e53e3e', fontSize: '0.95rem', whiteSpace: 'nowrap' }}>
                          {isPositive ? `+${money(tx.amount)}` : `-${money(tx.amount)}`}
                        </td>
                        <td style={{ padding: '14px 16px', textAlign: 'right', fontWeight: 600, color: 'var(--c-text)', fontSize: '0.9rem', whiteSpace: 'nowrap' }}>
                          {money(tx.balance_after)}
                        </td>
                        <td style={{ padding: '14px 16px', textAlign: 'center' }}>
                          <span style={{ fontWeight: 700, fontSize: '0.78rem' }}>{TX_STATUS[tx.status] || tx.status}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* Topup Modal */}
      {showTopup && (
        <dialog ref={topupDialog} className="walletTopupDialog" aria-labelledby="wallet-topup-title"
          onCancel={event => { event.preventDefault(); if (!busy) closeTopup(); }}>
            {/* Modal header */}
            <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', padding: '20px 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <WalletIcon size={22} style={{ color: '#fff' }} />
                <h2 id="wallet-topup-title" style={{ margin: 0, color: '#fff', fontFamily: 'var(--font-display)', fontSize: '1.2rem' }}>Nạp tiền vào Ví AI FLOWER</h2>
              </div>
              <button type="button" aria-label="Đóng" autoFocus disabled={busy} onClick={closeTopup} className="walletTopupClose" style={{ background: 'rgba(255,255,255,0.15)', border: 'none', borderRadius: '50%', width: 32, height: 32, cursor: 'pointer', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleTopup} className="walletTopupForm" aria-busy={busy}>
              <div className="walletTopupBody">
              {/* Quick amounts */}
              <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 700, marginBottom: 10, color: 'var(--c-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>Chọn nhanh số tiền nạp</label>
              <div className="walletTopupAmounts">
                {QUICK_AMOUNTS.map(amt => {
                  const sel = amount === amt;
                  return (
                    <button key={amt} type="button" aria-pressed={sel} disabled={busy} onClick={() => setTopupAmount(String(amt))}
                      style={{ padding: '10px 8px', borderRadius: 10, border: `2px solid ${sel ? 'var(--c-primary)' : 'var(--c-border)'}`, background: sel ? 'var(--c-primary-light)' : 'var(--c-canvas)', color: sel ? 'var(--c-primary)' : 'var(--c-text)', fontWeight: 700, fontSize: '0.82rem', cursor: 'pointer', transition: 'all 0.15s' }}>
                      {money(amt)}
                    </button>
                  );
                })}
              </div>

              {/* Custom amount */}
              <div style={{ marginBottom: 16 }}>
                <label htmlFor="wallet-topup-amount" style={{ display: 'block', fontSize: '0.82rem', fontWeight: 700, marginBottom: 6, color: 'var(--c-muted)' }}>Số tiền nạp tùy chỉnh (VNĐ)</label>
                <input id="wallet-topup-amount" type="text" inputMode="numeric" aria-invalid={Boolean(topupAmount && !validAmount)} aria-describedby="wallet-topup-range" value={topupAmount} onChange={e => setTopupAmount(e.target.value)} required
                  style={{ width: '100%', padding: '12px 16px', borderRadius: 10, border: '2px solid var(--c-border)', fontSize: '1.1rem', fontWeight: 700, color: 'var(--c-text)', background: 'var(--c-canvas)', outline: 'none', boxSizing: 'border-box' }} />
                <small id="wallet-topup-range">Nhập số nguyên từ {money(minTopup)} đến {money(maxTopup)}.</small>
              </div>

              {/* Note */}
              {liveTopup ? <div className="walletTopupPreview">
                <strong>Chuyển khoản VietQR qua payOS</strong>
                <p>Số dư cập nhật khi payOS xác nhận đã nhận đúng số tiền.</p>
              </div> : demoTopup ? <div style={{ marginBottom: 24 }}>
                <label htmlFor="wallet-topup-note" style={{ display: 'block', fontSize: '0.82rem', fontWeight: 700, marginBottom: 6, color: 'var(--c-muted)' }}>Ghi chú</label>
                <input id="wallet-topup-note" type="text" value={topupNote} onChange={e => setTopupNote(e.target.value)}
                  style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', background: 'var(--c-canvas)', outline: 'none', boxSizing: 'border-box' }} />
                <small style={{ color: 'var(--c-muted)', fontSize: '0.75rem', marginTop: 4, display: 'block' }}>* Chức năng nạp tiền mô phỏng phục vụ báo cáo và demo. Số dư được ghi nhận ngay lập tức.</small>
              </div> : <div className="walletTopupPreview">
                <strong>Nạp tiền trực tuyến đang được phát triển.</strong>
                <dl>
                  <div><dt>Phương thức</dt><dd>Chưa có cổng thanh toán</dd></div>
                  <div><dt>Số tiền nạp</dt><dd>{validAmount ? money(amount) : '—'}</dd></div>
                  <div><dt>Phí và tổng thanh toán</dt><dd>Chưa xác định</dd></div>
                  <div><dt>Trạng thái</dt><dd>Chưa tạo giao dịch</dd></div>
                </dl>
              </div>}

              {/* Error in modal */}
              {error && <div role="alert" style={{ padding: '10px 14px', background: '#fff5f5', border: '1px solid #fed7d7', borderRadius: 8, color: '#c53030', fontSize: '0.85rem', marginBottom: 16 }}>{error}</div>}

              </div>
              <div className="walletTopupActions">
                <button type="button" disabled={busy} onClick={closeTopup}
                  style={{ flex: 1, padding: '13px', borderRadius: 10, border: '2px solid var(--c-border)', background: '#fff', color: 'var(--c-text)', fontWeight: 700, cursor: 'pointer', fontSize: '0.9rem' }}>
                  Hủy
                </button>
                <button type="submit" disabled={busy || !validAmount || (!demoTopup && !liveTopup)}
                  style={{ flex: 2, padding: '13px', borderRadius: 10, border: 'none', background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', color: '#fff', fontWeight: 800, cursor: busy ? 'not-allowed' : 'pointer', fontSize: '0.9rem', opacity: busy ? 0.7 : 1, boxShadow: '0 4px 16px rgba(30,57,42,0.25)' }}>
                  {busy ? 'Đang xử lý...' : liveTopup ? 'Tạo mã VietQR' : demoTopup && validAmount ? `Nạp ${money(amount)}` : 'Tiếp tục thanh toán'}
                </button>
              </div>
            </form>
        </dialog>
      )}
    </main>
  );
}
