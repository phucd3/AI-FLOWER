import assert from 'node:assert/strict'

// Called with two independently signed-in pages and a parcel with verified receipt.
export async function exerciseReviewLifecycle(customer, admin, origin, orderId) {
  const go = (page, path) => page.goto(new URL(path, origin).href, { waitUntil: 'domcontentloaded' })
  const png = { name: 'flowers.png', mimeType: 'image/png', buffer: Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGP8zwACTGCSAQANHQEDgslx/wAAAABJRU5ErkJggg==', 'base64') }
  await go(customer, '/profile')
  const parcel = customer.getByRole('article').filter({ has: customer.getByText(`Đơn hàng #${orderId}`, { exact: true }) })
  await parcel.getByRole('button', { name: /^Đánh giá / }).first().click()
  const form = customer.getByRole('form', { name: 'Viết đánh giá' })
  await form.getByLabel('Số sao').selectOption('4')
  await form.getByLabel('Nhận xét').fill('Hoa đúng số lượng khi giao.')
  await form.locator('input[type=file]').setInputFiles(png)
  const [created] = await Promise.all([customer.waitForResponse(r => r.url().endsWith('/reviews/with-images')),
    form.getByRole('button', { name: 'Gửi đánh giá', exact: true }).click()])
  assert.equal(created.status(), 201)
  const review = await created.json()
  assert.equal(review.order_id, orderId)
  assert.equal(review.image_ids.length, 1)
  const article = customer.getByRole('article', { name: `Đánh giá ${review.id}`, exact: true })
  await article.getByRole('button', { name: 'Sửa đánh giá' }).click()
  await article.getByLabel('Số sao').selectOption('5')
  await article.getByLabel('Nhận xét').fill('Hoa tươi và giao đủ.')
  await article.getByRole('button', { name: /^Bỏ ảnh đã lưu / }).click()
  await article.locator('input[type=file]').setInputFiles(png)
  const [edited] = await Promise.all([customer.waitForResponse(r => r.url().endsWith(`/${review.id}/with-images`)),
    article.getByRole('button', { name: 'Lưu đánh giá' }).click()])
  assert.equal(edited.status(), 200)
  const next = await edited.json()
  assert.equal(next.rating, 5)
  assert.deepEqual(next.image_ids.length, 1)
  assert.notDeepEqual(next.image_ids, review.image_ids)
  const path = `/api/v1/reviews/${review.id}/images/${next.image_ids[0]}`
  await go(admin, '/admin')
  await admin.getByRole('button', { name: 'Đánh giá sản phẩm', exact: true }).click()
  const queueItem = admin.getByRole('article', { name: `Đánh giá ${review.id}`, exact: true })
  for (const [action, status] of [['HIDE', 404], ['RESTORE', 200], ['DELETE', 404], ['RECOVER', 200]]) {
    await queueItem.getByLabel('Thao tác').selectOption(action)
    await queueItem.getByLabel('Lý do quyết định').fill('Đã kiểm tra chứng từ thử nghiệm.')
    if (action === 'DELETE') admin.once('dialog', dialog => dialog.accept())
    if (action === 'RECOVER') await queueItem.getByRole('checkbox').check()
    const [decision] = await Promise.all([admin.waitForResponse(r => r.url().endsWith(`/${review.id}/moderate`)),
      queueItem.getByRole('button', {name: 'Lưu quyết định'}).click()])
    assert.equal(decision.status(), 200)
    assert.equal((await customer.request.get(new URL(path, origin).href)).status(), status)
  }
  await go(customer, '/product/' + review.product_id)
  await customer.getByText('Hoa tươi và giao đủ.', { exact: true }).waitFor()
  const image = customer.getByRole('img', {name: `Ảnh đánh giá ${next.image_ids[0]}`})
  await image.scrollIntoViewIfNeeded()
  await image.evaluate(img => img.decode())
  console.log('PASS verified buyer creates and edits with photos, Admin hides, restores, deletes and approves recovery; public image visibility follows each decision')
}
