import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { deliveryAddressDraft, deliveryAddressForStorage, formatDeliveryAddress } from '../src/utils/deliveryAddress'
import CommercialLocationPicker from '../src/components/CommercialLocationPicker'

function Harness() {
  const [location, setLocation] = useState(() => {
    const saved = sessionStorage.getItem('address-fixture')
    return saved ? deliveryAddressDraft(JSON.parse(saved))
      : { address: '', ward: '', city: 'Hà Nội', district: '', latitude: '', longitude: '', proof: '' }
  })
  const setPin = point => setLocation(current => ({ ...current, ...point, proof: '' }))
  return <main style={{ maxWidth: 1100, margin: '0 auto', padding: 16 }}>
    <CommercialLocationPicker
      {...location}
      locationVerificationToken={location.proof}
      locationVerificationConfirmed={location.location_verification_confirmed}
      onConfirmLocation={confirmed => setLocation(current => ({ ...current, location_verification_confirmed: confirmed }))}
      onChangeAddress={address => setLocation(current => ({ ...current, address, location_verification_confirmed: false }))}
      onChangeWard={ward => setLocation(current => ({ ...current, ward, location_verification_confirmed: false }))}
      onPickPlace={place => {
        const { location_verification_token, ...fields } = place
        setLocation(current => ({ ...current, ...fields, proof: location_verification_token || '', location_verification_confirmed: false }))
      }}
      onPin={setPin}
    />
    <button type="button" onClick={() => sessionStorage.setItem('address-fixture',
      JSON.stringify({ ...location, address: deliveryAddressForStorage(location), proof: '' }))}>Lưu fixture</button>
    <p>{formatDeliveryAddress(location.address, location.district, location.city, location.ward)}</p>
    <output aria-label="Kết quả địa chỉ" style={{ display: 'block', maxWidth: '100%', overflowWrap: 'anywhere' }}>{JSON.stringify(location)}</output>
  </main>
}

createRoot(document.getElementById('root')).render(<Harness />)
