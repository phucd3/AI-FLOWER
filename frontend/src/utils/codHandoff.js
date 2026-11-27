const afterPickup = ['PICKED_UP', 'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER', 'DELIVERED']

export function driverCashStep(job, advance) {
  if (!job.cod || job.cod.return_reported) return null
  const amount = advance ? job.cod.goods_amount : job.cod.total
  const state = advance ? job.cod.advance_state : job.cod.collection_state
  if (!(Number(amount) > 0)) return null
  const eligible = advance
    ? job.status === 'ARRIVED_AT_SHOP' || (state === 'REJECTED' && afterPickup.includes(job.status))
    : job.status === 'DELIVERED'
  if (!eligible && !(advance && state)) return null
  return { amount, state, canSubmit: eligible && (state == null || state === 'REJECTED') }
}
