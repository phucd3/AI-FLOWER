import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright'

const [executablePath, origin = 'http://127.0.0.1:5239', out = 'output/assistant-layout', phase = 'green'] = process.argv.slice(2)
assert(executablePath && /^http:\/\/127\.0\.0\.1:\d+$/u.test(origin), 'Use loopback TEST only')
assert(['baseline', 'green'].includes(phase))
await fs.mkdir(out, { recursive: true })
const browser = await chromium.launch({ executablePath, args: ['--no-proxy-server'] })
const viewports = [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800],[390,460]]
const cases = []
const product = id => ({ id, name: `Bó hoa TEST ${id} · tên mẫu và cửa hàng dài để kiểm bố cục`, shop: 'Cửa hàng tổng hợp TEST',
  displayPrice: 350000, minPrice:350000, maxPrice:350000, reviews:0, stock:5,
  deliveryLabel:'Chưa xác minh ngày giao', variants:[], sold_quantity:null, sold_quantity_status:'UNKNOWN',
  image_url:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4cOIMAAUwAoVf9Uo9AAAAAElFTkSuQmCC' })
const history = { id:'layout-fixture', accountId:7, title:'Hội thoại TEST', updatedAt:'2026-12-14T00:00:00Z', conversation:[],
  messages:[{role:'ai',text:'Xin chào TEST'}, ...Array.from({length:8},(_,i)=>({role:i%2?'ai':'user',
    text:`Hội thoại thử nghiệm ${i+1}. Tôi muốn tìm bó hoa đúng loại, màu và ngân sách. `.repeat(3),
    ...(i===7?{products:[product(1),product(2),product(3)]}:{})}))] }
try {
  for (const mode of ['widget','full']) {
    const page = await browser.newPage({ viewport: { width:390, height:844 } })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(history => {
      localStorage.setItem('flowerai_assistant_v2:7:active',JSON.stringify(history))
      localStorage.setItem('flowerai_assistant_v2:7',JSON.stringify([history]))
    }, history)
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      if (!url.pathname.startsWith('/api/')) return route.continue()
      if (url.pathname.endsWith('/auth/me')) return route.fulfill({json:{id:7,role:'CUSTOMER',full_name:'Khách TEST'}})
      if (url.pathname.endsWith('/storefront-mode')) return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}}})
      if (url.pathname.endsWith('/products')) return route.fulfill({json:[]})
      if (url.pathname.endsWith('/cart')) return route.fulfill({json:{items:[]}})
      if (url.pathname.endsWith('/ai/capabilities')) return route.fulfill({json:{local_image_search:{enabled:false}}})
      if (url.pathname.endsWith('/ai/search')) return route.fulfill({json:{reply:'Phản hồi TEST',products:[],intent:'NO_MATCH'}})
      return route.fulfill({json:[]})
    })
    await page.goto(`${origin}/e2e/assistant-layout-harness.html?mode=${mode}`)
    if (mode==='widget') await page.getByRole('button',{name:'Mở trợ lý AI',exact:true}).click()
    await page.getByText('Hội thoại thử nghiệm 8.',{exact:false}).waitFor()
    const composer = page.getByRole('textbox',{name:'Mô tả hoa muốn tìm',exact:true})
    await composer.fill('Dòng yêu cầu số một\nDòng thứ hai\nDòng thứ ba\nDòng thứ tư\nDòng thứ năm')
    for (const [width,height] of viewports) {
      await page.setViewportSize({width,height})
      const geometry = await page.locator('.assistant-ui').evaluate(node => {
        const rect = selector => {const r=node.querySelector(selector).getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom}}
        const body=node.querySelector('.chatBody'), panel=node.querySelector('.chatPanel'), main=node.querySelector('.chatMain')
        return {panel:rect('.chatPanel'),head:rect('.chatHead'),body:rect('.chatBody'),composer:rect('.assistantComposer'),input:rect('textarea'),
          panelDisplay:getComputedStyle(panel).display,mainDisplay:getComputedStyle(main).display,
          bodyMinHeight:getComputedStyle(body).minHeight,bodyMaxHeight:getComputedStyle(body).maxHeight,
          composerOverflow:getComputedStyle(node.querySelector('.assistantComposer')).overflowY,
          viewport:{width:innerWidth,height:innerHeight},documentWidth:document.documentElement.scrollWidth}
      })
      cases.push({mode,width,height,...geometry})
      if (phase==='green') {
        assert(geometry.body.bottom<=geometry.composer.y+1,`${mode} body overlaps composer at ${width}x${height}`)
        assert(geometry.body.height>=48,`${mode} body must retain usable height at ${width}x${height}`)
        assert(geometry.panel.x>=-1 && geometry.panel.right<=width+1 && geometry.panel.y>=-1 && geometry.panel.bottom<=height+1,
          `${mode} panel escapes viewport at ${width}x${height}: ${JSON.stringify(geometry)}`)
        assert(geometry.documentWidth<=width+1,`${mode} horizontal page overflow at ${width}px`)
      }
    }
    await page.setViewportSize({width:390,height:460})
    await page.screenshot({path:path.join(out,`${phase}-${mode}-low-height.png`),fullPage:true})
    assert.deepEqual(errors,[])
    await page.close()
  }
  await fs.writeFile(path.join(out,`${phase}-layout-results.json`),JSON.stringify({scope:'Browser layout with synthetic API/history, no Backend/provider',phase,cases},null,2))
  console.log(`${phase.toUpperCase()} assistant layout captured ${cases.length} viewport/mode combinations`)
} finally {await browser.close()}
