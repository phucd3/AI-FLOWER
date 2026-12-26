import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildProductGallery, nextProductImage } from '../src/utils/productGallery.js'
import { businessDate, deliverySlotStatus, checkoutErrorMessage, formatDeliveryDate } from '../src/utils/checkoutSchedule.js'

const origin = 'https://staging.example.com'
const gallery = product => buildProductGallery(product, origin)
test('main and first variant sharing an image use one thumbnail without losing variant associations', () => {
  const { entries, byVariant } = gallery({
    image_url: '/media/rose.jpg',
    image_urls: ['/media/rose.jpg?cacheBust=123'],
    variants: [
      { id: 1, image_urls: [origin + '/media/rose.jpg'] },
      { id: 2, image_urls: ['/media/tulip.jpg'] },
      { id: 3, image_urls: ['/media/tulip.jpg'] },
    ],
  })
  assert.deepEqual(entries.map(item => item.url), ['/media/rose.jpg', '/media/tulip.jpg'])
  assert.equal(byVariant.get(1), entries[0].key)
  assert.equal(byVariant.get(2), entries[1].key)
  assert.equal(byVariant.get(3), entries[1].key)
})
test('different origin, path case and content selector remain separate', () => {
  const images = ['/media/rose.jpg?id=1', '/media/rose.jpg?id=2',
    'https://other.example.com/media/rose.jpg?id=1', '/media/Rose.jpg?id=1']
  assert.deepEqual(gallery({ image_urls: images }).entries.map(item => item.url), images)
})
test('trusted metadata aliases link media across URLs and retain primary ordering', () => {
  const primary = { url: '/media/main.jpg', asset_id: 'original' }
  const hash = 'a'.repeat(64)
  const result = gallery({ image_url: primary, image_urls: [{ url: '/media/second.jpg', sha256: hash }],
    variants: [{ id: 1, image_urls: [{ url: '/media/copy.jpg', asset_id: 'original', sha256: hash }] }] })
  assert.equal(result.entries.length, 1)
  assert.equal(result.entries[0].url, primary.url)
  assert.equal(result.byVariant.get(1), result.entries[0].key)
})
test('legacy data without variant images, videos, or any media remains usable', () => {
  assert.equal(gallery({ image_url: '/media/legacy.jpg', variants: [{ id: 1 }] }).entries[0].type, 'image')
  assert.equal(gallery({ video_urls: ['/media/video.mp4'] }).entries[0].type, 'video')
  assert.equal(gallery({}).entries[0].type, 'emoji')
})
test('slot time uses the Vietnam business date and differentiates capacity from policy', () => {
  const now = Date.parse('2026-11-22T17:15:00Z')
  assert.equal(businessDate(now), '2026-11-23')
  assert.equal(businessDate(now, 1), '2026-11-24')
  assert.equal(deliverySlotStatus({ slot: '00:00-01:00', available: true }, '2026-11-23', now), 'past')
  assert.equal(deliverySlotStatus({ slot: '17:00-18:00', available: true }, '2026-11-23', now), 'available')
  assert.equal(deliverySlotStatus({ slot: '17:00-18:00', shops: [{ reason: 'full' }] }, '2026-11-23', now), 'full')
  assert.equal(deliverySlotStatus({ slot: '17:00-18:00', shops: [{ reason: 'slot_not_configured' }] }, '2026-11-23', now), 'unavailable')
  assert.match(checkoutErrorMessage({ message: 'customer coordinates missing' }), /chưa có tọa độ/)
})

test('date display follows Vietnamese order and the server cutoff closes a slot before its start', () => {
  assert.equal(formatDeliveryDate('2026-12-28'), '28/12/2026')
  assert.equal(formatDeliveryDate(''), '')
  const cutoff = Date.parse('2026-12-28T10:30:00Z')
  const slot = { slot: '18:00-19:00', available: true, order_cutoff_utc: '2026-12-28T10:30:00Z' }
  assert.equal(deliverySlotStatus(slot, '2026-12-28', cutoff - 1), 'available')
  assert.equal(deliverySlotStatus(slot, '2026-12-28', cutoff), 'cutoff')
  assert.equal(deliverySlotStatus(slot, '2026-12-28', Date.parse('2026-12-28T11:00:00Z')), 'past')
})

test('checkout explains a cumulative pilot exposure limit in customer language', () => {
  const message = checkoutErrorMessage({ message: 'COMMERCIAL_PILOT_EXPOSURE_LIMIT', status: 409 })
  assert.match(message, /hạn mức an toàn cộng dồn/)
  assert.doesNotMatch(message, /kiểm tra địa chỉ, lịch giao/)
})


test('videos lead and ended video can select the variant or first shared image', () => {
  const { entries, byVariant } = gallery({ image_url: '/media/main.jpg', video_urls: ['/media/clip.mp4'], variants: [{ id: 1 }, { id: 2, image_urls: ['/media/other.jpg'] }] })
  assert.equal(entries[0].type, 'video')
  assert.equal(nextProductImage(entries, byVariant.get(1)).url, '/media/main.jpg')
  assert.equal(nextProductImage(entries, byVariant.get(2)).url, '/media/other.jpg')
  assert.equal(nextProductImage(gallery({ video_urls: ['/media/clip.mp4'] }).entries), null)
})
