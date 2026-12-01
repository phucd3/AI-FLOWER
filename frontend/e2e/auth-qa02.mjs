import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

export async function verifyAuthForms(browser, origin, signIn) {
  const screenshots = process.env.QA02_SCREENSHOTS
  if (screenshots) await mkdir(screenshots, { recursive: true })

  async function capture(page, name, width) {
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), name + ' overflows')
    if (screenshots) await page.screenshot({ path: join(screenshots, name + '-' + width + '.png') })
  }

  const anonymous = await browser.newContext({ ignoreHTTPSErrors: true })
  const member = await browser.newContext({ ignoreHTTPSErrors: true })
  try {
    const page = await anonymous.newPage()
    const account = await member.newPage()
    const pageErrors = []
    for (const tab of [page, account]) tab.on('pageerror', error => pageErrors.push(error.name))

    let sends = 0
    await page.route('**/api/v1/auth/forgot-password', route => {
      if (route.request().method() !== 'POST') return route.continue()
      sends += 1
      if (route.request().postDataJSON().email === 'qa02-throttled@example.org') {
        return route.fulfill({ status: 429, headers: { 'Retry-After': '75' }, json: { detail: 'Too many requests' } })
      }
      return route.fulfill({ json: { message: 'Nếu tài khoản đủ điều kiện, bạn sẽ nhận được mã khôi phục qua email.', resend_after_seconds: 43 } })
    })
    await signIn(account)
    for (const width of [390, 1440]) {
      for (const tab of [page, account]) await tab.setViewportSize({ width, height: 920 })
      await page.goto(origin + '/login')
      const remember = page.locator('label.authRemember')
      const checked = () => remember.locator('input').evaluate(input => input.checked)
      await remember.waitFor()
      assert(!await checked())
      await capture(page, 'login', width)
      await page.evaluate(() => localStorage.setItem('flowerai_remember_email', 'qa02-remember@example.org'))
      await page.reload()
      assert(await checked())
      assert.equal(await page.getByLabel('Email', { exact: true }).inputValue(), 'qa02-remember@example.org')
      await remember.click()
      assert(!await checked())
      assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_remember_email')), null)

      await page.goto(origin + '/register')
      const registerPassword = page.getByLabel('Mật khẩu', { exact: true })
      await registerPassword.fill('abc123')
      await page.getByText('Mật khẩu phải có ít nhất 12 ký tự.', { exact: true }).waitFor()
      await registerPassword.clear()
      await capture(page, 'register', width)

      await page.goto(origin + '/forgot-password')
      const email = page.getByLabel('Email', { exact: true })
      await email.fill('qa02-throttled@example.org')
      await page.getByRole('button', { name: 'Gửi mã OTP khôi phục' }).click()
      await page.getByText('Bạn đã gửi quá nhiều yêu cầu. Vui lòng chờ rồi thử lại.', { exact: true }).waitFor()
      assert(await page.getByRole('button', { name: /Thử lại sau 7[0-5] giây/ }).isDisabled())
      assert.equal(await email.inputValue(), 'qa02-throttled@example.org')
      await email.fill('qa02-ui@example.org')
      const initialSends = sends
      await page.getByRole('button', { name: 'Gửi mã OTP khôi phục' }).click()
      const confirmation = page.getByLabel('Xác nhận mật khẩu mới')
      await confirmation.waitFor()
      assert.equal(sends, initialSends + 1)
      await page.getByText(/Có thể gửi lại mã sau (4[0-3]|39) giây/).waitFor()
      assert(await page.getByRole('button', { name: 'Gửi lại mã OTP' }).isDisabled())
      const firstDigit = page.getByRole('textbox', { name: 'Chữ số thứ 1' })
      assert.equal(await firstDigit.getAttribute('autocomplete'), 'one-time-code')
      assert(await firstDigit.evaluate(input => input === document.activeElement))
      await firstDigit.evaluate(input => {
        const clipboardData = new DataTransfer()
        clipboardData.setData('text', '123456')
        input.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData }))
      })
      assert.equal(await page.getByRole('textbox', { name: 'Chữ số thứ 6' }).inputValue(), '6')
      const password = page.getByLabel('Mật khẩu mới', { exact: true })
      await password.fill('Abc fixture 123')
      await confirmation.fill('Other fixture 123')
      await page.getByText('Mật khẩu xác nhận chưa khớp.', { exact: true }).waitFor()
      await page.getByRole('button', { name: 'Hiện mật khẩu', exact: true }).first().click()
      assert.equal(await password.getAttribute('type'), 'text')
      await page.getByRole('button', { name: 'Ẩn mật khẩu', exact: true }).click()
      await page.getByRole('button', { name: 'Đổi email' }).click()
      await page.getByLabel('Email', { exact: true }).fill('qa02-second@example.org')
      await page.getByRole('button', { name: 'Gửi mã OTP khôi phục' }).click()
      await confirmation.waitFor()
      for (const field of [password, confirmation, firstDigit]) assert.equal(await field.inputValue(), '')
      await capture(page, 'reset-password', width)

      for (const name of ['settings', 'profile']) {
        await account.goto(origin + '/' + name)
        const nextPassword = account.locator('input[autocomplete="new-password"]').first()
        await nextPassword.fill('abc123')
        await account.getByText('Mật khẩu phải có ít nhất 12 ký tự.', { exact: true }).waitFor()
        await nextPassword.clear()
        await nextPassword.scrollIntoViewIfNeeded()
        await capture(account, name, width)
      }
    }
    assert.deepEqual(pageErrors, [])
    console.log('PASS QA-02 browser login, register, reset, settings and profile at 390px/1440px')
  } finally {
    await member.close()
    await anonymous.close()
  }
}
