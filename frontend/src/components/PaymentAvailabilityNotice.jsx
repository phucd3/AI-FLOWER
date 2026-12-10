import './payment-availability.css'
import { COMMERCIAL_LIVE } from '../services/api'
import { useStore } from '../context/StoreContext'
import { operationalNotice } from '../utils/operationalMode'

// Contextual information only. Server capabilities and write guards remain authoritative.
export default function PaymentAvailabilityNotice() {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const text = COMMERCIAL_LIVE ? operationalNotice(storefrontMode, storefrontModeStatus) : ''
  return text ? <p className="paymentAvailabilityNotice" role="status">{text}</p> : null
}
