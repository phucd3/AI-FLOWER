import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const origin = 'https://www.academic.test'
const [, , port, executablePath] = process.argv
const passwords = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { data += chunk }).on('end', () => resolve(data))
}))
const browser = await chromium.launch({
  executablePath,
  args: ['--no-proxy-server', `--host-resolver-rules=MAP www.academic.test 127.0.0.1:${port}`],
})
try {
  for (const width of [320, 390, 768, 1440]) {
    const page = await browser.newPage({ viewport: { width, height: 900 }, ignoreHTTPSErrors: true })
    await page.goto(origin + '/register')
    const customer = page.getByRole('radio', { name: /Khách hàng/ })
    const seller = page.getByRole('radio', { name: /Người bán/ })
    const driver = page.getByRole('radio', { name: /Tài xế/ })
    await customer.waitFor()
    assert.equal(await customer.getAttribute('aria-checked'), 'true')
    const google = page.getByRole('button', { name: 'Tiếp tục với Google' })
    await google.waitFor()
    await google.click()
    await page.getByRole('alert').filter({ hasText: 'Vui lòng đồng ý' }).waitFor()
    await seller.click()
    await page.getByLabel('Tên shop / doanh nghiệp').waitFor()
    await page.getByLabel('Địa chỉ cửa hàng').waitFor()
    assert.equal(await google.count(), 0)
    await driver.click()
    await page.getByLabel('Biển số phương tiện').waitFor()
    await page.getByLabel('Khu vực hoạt động').waitFor()
    assert.equal(await google.count(), 0)
    assert.equal(await page.getByRole('checkbox').isChecked(), false)
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      `Horizontal overflow at ${width}px`)
    await page.context().close()
  }
  console.log('PASS Customer/Seller/Driver mobile registration and Google consent at 320, 390, 768, 1440px')

  async function signIn(email, password, heading) {
    const page = await browser.newPage({ ignoreHTTPSErrors: true })
    await page.goto(origin + '/login')
    await page.locator('input[type=email]').fill(email)
    await page.locator('input[type=password]').fill(password)
    await page.locator('form button.authSubmit').click()
    await heading(page)
    return page
  }
  const pending = await signIn('public-seller@example.com', 'publicFixture-123',
    page => page.getByRole('heading', { name: 'Hồ sơ đăng ký' }).waitFor())
  await pending.getByText('Từ chối thử nghiệm').waitFor()
  await pending.context().close()

  const admin = await signIn('academic-admin@example.com', passwords.admin,
    page => page.getByRole('button', { name: 'Duyệt hồ sơ' }).waitFor())
  await admin.getByRole('button', { name: 'Duyệt hồ sơ' }).click()
  await admin.getByRole('button', { name: /Synthetic User · SELLER/ }).click()
  await admin.getByRole('heading', { name: 'Lịch sử xét duyệt' }).waitFor()
  await admin.getByText('Fixture only', { exact: true }).waitFor()
  await admin.context().close()
  console.log('PASS pending Seller status and Admin review detail in browser')
} finally {
  await browser.close()
}
