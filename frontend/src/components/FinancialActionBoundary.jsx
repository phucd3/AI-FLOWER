import { useStore } from '../context/StoreContext'
import { COMMERCIAL_LIVE } from '../services/api'
import { financialActionsAvailable } from '../utils/operationalMode'

// Presentation only: the API and service layer independently reject mutations.
// Keep this around action forms, never the independent read-only payOS lookup.
export default function FinancialActionBoundary({ children }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  if (financialActionsAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)) return children
  return <fieldset disabled style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
    <legend>Thao tác tài chính chưa được mở</legend>
    {children}
  </fieldset>
}
