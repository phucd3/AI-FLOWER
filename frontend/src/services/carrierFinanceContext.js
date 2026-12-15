const positive=value=>Number.isSafeInteger(value)&&value>0
const money=value=>Number.isSafeInteger(value)&&value>=0
const object=value=>value!==null&&typeof value==='object'&&!Array.isArray(value)
export function carrierFinanceContext(value,parcelId) {
  if(!object(value)||value.parcel_id!==Number(parcelId)||!positive(value.parcel_id)||!positive(value.current_user_id)||value.actor_role!=='ADMIN'||typeof value.business_write_allowed!=='boolean'||!money(value.goods_cap_vnd)||!money(value.freight_cap_vnd))return false
  if(!Array.isArray(value.documents)||!value.documents.every(doc=>object(doc)&&typeof doc.id==='string'&&/^[a-f0-9]{32}$/.test(doc.id)))return false
  return Array.isArray(value.cases)&&value.cases.every(row=>object(row)&&positive(row.id)&&Array.isArray(row.events)&&row.events.every(event=>object(event)&&positive(event.id)&&typeof event.action==='string'&&object(event.details)&&(event.action!=='RESOLVE'||(['RELEASE','REFUND_AUTHORIZED'].includes(event.details.outcome)&&(event.details.outcome!=='REFUND_AUTHORIZED'||(money(event.details.goods_vnd)&&money(event.details.freight_vnd)))))))
}
