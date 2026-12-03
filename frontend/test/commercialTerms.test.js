import assert from 'node:assert/strict'
import test from 'node:test'
import { canShowPublicEmailSignup, commercialTermsPublication, commercialTermsVersion, matchesCommercialTerms } from '../src/utils/commercialTerms.js'

const release = {
  VITE_COMMERCIAL_TERMS_APPROVED: 'true',
  VITE_COMMERCIAL_OPERATOR_NAME: 'Test Operator',
  VITE_COMMERCIAL_OPERATOR_ADDRESS: 'Test address',
  VITE_COMMERCIAL_SUPPORT_EMAIL: 'support@example.test',
  VITE_COMMERCIAL_ORDERS_RETENTION_MONTHS: '12',
  VITE_COMMERCIAL_DELIVERY_EVIDENCE_RETENTION_MONTHS: '3',
  VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS: '24',
}

test('approval and all public policy fields are required to publish', () => {
  assert.deepEqual(commercialTermsPublication(release).periods, { orders: 12, evidence: 3, payments: 24 })
  assert.equal(commercialTermsPublication(release).approved, true)
  for (const field of Object.keys(release)) {
    assert.equal(commercialTermsPublication({ ...release, [field]: '' }).approved, false, field)
  }
})

test('an invalid contact or retention period leaves the terms in draft', () => {
  assert.equal(commercialTermsPublication({ ...release, VITE_COMMERCIAL_SUPPORT_EMAIL: 'invalid' }).approved, false)
  for (const duration of ['0', '-1', '1.5', '1e3', '9007199254740993']) {
    const candidate = { ...release, VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS: duration }
    assert.equal(commercialTermsPublication(candidate).approved, false, duration)
  }
})

test('the approved operator displays the current brand with its original contact details', () => {
  const operator = 'Test Operator – Ai FlowER'
  const settings = { ...release, VITE_COMMERCIAL_OPERATOR_NAME: operator }
  assert.equal(commercialTermsPublication(settings).operator, 'Test Operator – AI FLOWER')
  assert.equal(commercialTermsPublication(settings).support, release.VITE_COMMERCIAL_SUPPORT_EMAIL)
  assert.equal(settings.VITE_COMMERCIAL_OPERATOR_NAME, operator)
})



test('public registration terms have a separate version and explicit approval', () => {
  assert.equal(commercialTermsVersion(release), 'owner-pilot-2026-12-v2')
  assert.equal(matchesCommercialTerms({ terms_version: 'owner-pilot-2026-12-v2' }, release), true)
  assert.equal(matchesCommercialTerms({ terms_version: 'owner-pilot-2026-11-v1' }, release), false)
  const publicDraft = { ...release, VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS: 'true' }
  assert.equal(commercialTermsVersion(publicDraft), 'public-registration-2026-12-v2')
  assert.equal(commercialTermsPublication(publicDraft).approved, false)
  assert.equal(commercialTermsPublication({ ...publicDraft,
    VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED: 'true' }).approved, true)
})

test('public registration waits for approved matching terms in the deployed browser build', () => {
  const options = { email_public: true, commercial_email_public: true, terms_version: 'public-registration-2026-12-v2' }
  const draft = { ...release, VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS: 'true' }
  const published = { ...draft, VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED: 'true' }
  assert.equal(canShowPublicEmailSignup(options, release), false)
  assert.equal(canShowPublicEmailSignup(options, draft), false)
  assert.equal(canShowPublicEmailSignup(options, published), true)
  assert.equal(canShowPublicEmailSignup({ ...options, email_public: false }, published), false)
})
