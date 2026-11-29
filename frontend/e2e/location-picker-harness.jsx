import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import CommercialLocationPicker from '../src/components/CommercialLocationPicker'

function Harness() {
  const [location, setLocation] = useState({ address: '', city: 'Hà Nội', district: '', latitude: '', longitude: '', proof: '' })
  const setPin = point => setLocation(current => ({ ...current, ...point, proof: '' }))
  return <main style={{ maxWidth: 1100, margin: '0 auto', padding: 16 }}>
    <CommercialLocationPicker
      {...location}
      locationVerificationToken={location.proof}
      locationVerificationConfirmed={location.location_verification_confirmed}
      onConfirmLocation={confirmed => setLocation(current => ({ ...current, location_verification_confirmed: confirmed }))}
      onChangeAddress={address => setLocation(current => {
        const { location_verification_token: _proof, ...rest } = current
        return { ...rest, address, latitude: '', longitude: '', proof: '', location_verification_confirmed: false }
      })}
      onPickPlace={place => {
        const { location_verification_token, ...fields } = place
        setLocation(current => ({ ...current, ...fields, proof: location_verification_token || '', location_verification_confirmed: false }))
      }}
      onPin={setPin}
    />
    <output aria-label="Kết quả địa chỉ" style={{ display: 'block', maxWidth: '100%', overflowWrap: 'anywhere' }}>{JSON.stringify(location)}</output>
  </main>
}

createRoot(document.getElementById('root')).render(<Harness />)
