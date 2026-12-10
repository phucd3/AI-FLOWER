import { PUBLIC_REGISTRATION_TERMS_VERSION } from './commercialTerms.js'
export const TERMS_NOTICE_VERSION = PUBLIC_REGISTRATION_TERMS_VERSION
const key = id => Number.isSafeInteger(id) && id > 0 ? `flowerai_terms_notice:${id}:${TERMS_NOTICE_VERSION}` : null
export function termsNoticeSeen(id, storage) {
  const name = key(id)
  if (!name) return true
  try { return (storage ?? globalThis.localStorage)?.getItem(name) === 'seen' } catch { return false }
}
export function markTermsNoticeSeen(id, storage) {
  const name = key(id)
  if (name) try { (storage ?? globalThis.localStorage)?.setItem(name, 'seen') } catch { /* Informational notice; never replaces legal consent. */ }
}
