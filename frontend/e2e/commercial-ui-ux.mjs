// Synthetic layout/API fixtures only. Financial full-stack qualification remains separate.
import assert from 'node:assert/strict'
import {readFile,writeFile,mkdir,mkdtemp,rm} from 'node:fs/promises'
import {resolve,join} from 'node:path'
import {tmpdir} from 'node:os'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright'
import {verifyRoleCenters} from './role-center-ux.mjs'
const MODEL={model_id:'onnx-community/siglip2-base-patch16-224-ONNX',model_revision:'dedd1e35000301332db9d8d769b3c0f9d5af72ad',weights_sha256:'03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa',preprocessing_version:'siglip2-rgb-bilinear224-mean05-std05-v1'}
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/kCkAAAAASUVORK5CYII=','base64')
const products=Array.from({length:6},(_,i)=>({id:i+1,name:'Hoa hồng TEST '+(i+1),shop_name:'Vườn TEST',base_price:180000,min_price:180000,max_price:200000,review_count:2,rating:4.5,image_url:'/fixture.png',stock_quantity:5,variants:[{id:i+1,name:'Bó 10 cành',price:180000,stock_quantity:5,is_active:true}]}))

export async function verifyAssistantExperience(browser,origin,out,phase='after'){
 await mkdir(out,{recursive:true});const evidence=[]
for(const [width,height]of [[360,800],[390,844],[768,1024],[1024,768],[1280,720],[1366,768],[1920,1080]]){
 const context=await browser.newContext({viewport:{width,height}}),page=await context.newPage(),errors=[],modelLoads=[],blockedExternal=[];let failNext=false,aiRequests=0,holdReply=false,releaseReply=null
 page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.name))
 await page.route('**/*',async route=>{
  const url=new URL(route.request().url()),path=url.pathname
  if(url.origin!==origin){blockedExternal.push(url.hostname);if(url.hostname==='huggingface.co')modelLoads.push(url.hostname);return route.abort()}
  if(path==='/fixture.png')return route.fulfill({body:png,contentType:'image/png'})
  if(!path.startsWith('/api/'))return route.continue()
  const ok=json=>route.fulfill({json})
  if(path.endsWith('/auth/me'))return ok({id:2,role:'CUSTOMER',full_name:'Khách TEST',email:'fixture@example.invalid'})
  if(path.endsWith('/storefront-mode'))return ok({demo_read_only:false,operations:{operational_guard:true,cod_checkout:true,financial_decisions:false,wallet_spending:false}})
  if(path.endsWith('/ai/capabilities'))return ok({local_visual_search:{enabled:true,descriptor:MODEL,dimensions:768,image_sent_to_provider:false,weights_bytes:63267466,download_required:true,requires_active_customer:true,species_recognition:false},external_vision:{enabled:false}})
  if(path.endsWith('/ai/search')||path.endsWith('/ai/chat')){aiRequests++;if(holdReply)await new Promise(resolve=>{releaseReply=resolve});if(failNext){failNext=false;return route.fulfill({status:503,json:{detail:'TEST provider unavailable'}})}return ok({reply:'Các sản phẩm dưới đây lấy từ catalog TEST.',intent:'SEARCH',products,suggestions:[]})}
  if(path.endsWith('/cart'))return ok({items:[]})
  if(path.endsWith('/products'))return ok(products)
  return ok([])
 })
 await page.goto(origin+'/ai')
 if(phase==='after'&&width===390){
  const birthday=page.getByRole('button',{name:/^Mừng sinh nhật.*tông hồng/})
  await page.getByRole('button',{name:/^Lời chúc gửi trao.*Viết điều bạn muốn nói/}).waitFor()
  await birthday.focus()
  assert(await birthday.evaluate(button=>button===document.activeElement))
  await page.keyboard.press('Enter')
  await page.getByText('Gợi ý hoa sinh nhật màu hồng',{exact:true}).waitFor()
  await page.getByText('Các sản phẩm dưới đây lấy từ catalog TEST.',{exact:true}).waitFor()
 }else{
  await page.getByLabel('Mô tả hoa muốn tìm').fill('Tìm hoa hồng')
  await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
  await page.getByText('Các sản phẩm dưới đây lấy từ catalog TEST.',{exact:true}).waitFor()
 }
 await page.locator('input[type=file]').setInputFiles({name:'TEST.png',mimeType:'image/png',buffer:png})
 await page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true}).waitFor()
 const boxes=await page.evaluate(()=>{const box=s=>{const e=document.querySelector(s),r=e?.getBoundingClientRect();return r?{x:r.x,y:r.y,w:r.width,h:r.height,bottom:r.bottom}:null};const a=box('.imagePreview'),c=box('.chatInput');return{panel:box('.chatPanel'),messages:box('.chatBody'),attachment:a,composer:c,overlap:!!a&&!!c&&Math.min(a.bottom,c.bottom)>Math.max(a.y,c.y)+1,overflow:document.documentElement.scrollWidth>innerWidth+1,composerVisible:!!c&&c.bottom<=innerHeight+1}})
 await page.screenshot({path:out+`/${phase}-assistant-image-${width}.png`,fullPage:true})
 assert.equal(modelLoads.length,0,'No model request before explicit consent/send')
 if(phase==='after'){assert(!boxes.overlap);assert(!boxes.overflow);assert(boxes.composerVisible);assert(boxes.messages.h>=60);assert.deepEqual(errors,[])}
 if(phase==='after'&&width===390){
  assert(await page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true}).isDisabled(),'Image search stays disabled without consent')
  await page.getByRole('button',{name:'Bỏ ảnh mẫu'}).click()
  const box=page.getByLabel('Mô tả hoa muốn tìm')
  const beforeRequests=aiRequests
  await page.getByRole('button',{name:'So sánh Hoa hồng TEST 1',exact:true}).click()
  assert.match(await box.inputValue(),/^So sánh Hoa hồng TEST 1/)
  assert.equal(aiRequests,beforeRequests,'Compare prepares an editable question, never auto-sends')
  await box.fill(Array.from({length:12},(_,i)=>'Dòng TEST '+i).join('\n'))
  const height=await box.evaluate(e=>e.getBoundingClientRect().height);assert(height>48&&height<=146)
  await box.fill('TEST lỗi mạng')
  failNext=true;await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
  await page.getByText('Chưa nhận được phản hồi.',{exact:false}).waitFor()
  assert.equal(await page.getByText('TEST lỗi mạng',{exact:true}).count(),0,'Failed send is not persisted as completed')
  await page.getByRole('button',{name:'Thử lại',exact:true}).click()
  await page.getByText('TEST lỗi mạng',{exact:true}).waitFor()
  await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).waitFor({state:'visible'})
  await page.waitForFunction(()=>!document.querySelector('.chatInput textarea').disabled)
  holdReply=true
  await box.fill('TEST phản hồi chậm');await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
  for(let i=0;i<100&&!releaseReply;i++)await new Promise(resolve=>setTimeout(resolve,10))
  assert(releaseReply,'Delayed TEST response must actually be pending')
  await page.locator('.chatBody').evaluate(e=>{e.scrollTop=0;e.dispatchEvent(new Event('scroll',{bubbles:true}))})
  holdReply=false;releaseReply()
  await page.waitForFunction(()=>!document.querySelector('.chatInput textarea').disabled)
  await page.getByRole('button',{name:'Xem tin nhắn mới',exact:true}).waitFor()
  assert(await page.locator('.chatBody').evaluate(e=>e.scrollTop<2),'Incoming response must preserve reading position')
  await page.getByRole('button',{name:'Xem tin nhắn mới',exact:true}).click()
  assert(await page.locator('.chatBody').evaluate(e=>e.scrollHeight-e.scrollTop-e.clientHeight<2))
  const toggle=page.getByRole('button',{name:'Ẩn hoặc hiện lịch sử hội thoại'})
  if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click()
  const remove=page.getByRole('button',{name:/Xóa hội thoại/}).first()
  await writeFile(out+'/history-display.json',JSON.stringify(await page.evaluate(()=>({count:document.querySelectorAll('.recentDelete').length,hidden:document.querySelector('.recentChats')?.hidden,display:getComputedStyle(document.querySelector('.recentChats')).display,style:document.querySelector('.recentChats')?.getBoundingClientRect().toJSON()}))))
  await page.screenshot({path:out+'/assistant-history.png'})
  await remove.waitFor();const count=await page.getByRole('button',{name:/Xóa hội thoại/}).count()
  page.once('dialog',dialog=>dialog.dismiss());await remove.click()
  assert.equal(await page.getByRole('button',{name:/Xóa hội thoại/}).count(),count)
  page.once('dialog',dialog=>dialog.accept());await remove.click()
  assert.equal(await page.getByRole('button',{name:/Xóa hội thoại/}).count(),count-1)
  await toggle.click()
  await page.addScriptTag({content:await readFile(new URL('../node_modules/axe-core/axe.min.js',import.meta.url),'utf8')})
  const violations=await page.evaluate(async()=>(await axe.run('.assistant-ui')).violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.map(n=>n.target)})))
  await writeFile(out+'/assistant-accessibility.json',JSON.stringify({scope:'AUTOMATED_ASSISTANT_ONLY',violations},null,2))
  assert.deepEqual(violations,[])
  await page.goto(origin+'/')
  await page.getByRole('button',{name:'Mở trợ lý AI',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'Trợ lý AI nhanh'})
  await dialog.waitFor();await page.getByLabel('Mô tả hoa muốn tìm').waitFor()
  assert(await page.getByLabel('Mô tả hoa muốn tìm').evaluate(e=>e===document.activeElement))
  await page.screenshot({path:out+'/after-floating-390.png'})
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'})
  await page.waitForFunction(()=>document.activeElement===document.querySelector('.aiFab'))
  assert(await page.getByRole('button',{name:'Mở trợ lý AI',exact:true}).evaluate(e=>e===document.activeElement))
 }
 evidence.push({width,height,scope:'SYNTHETIC_UI_RENDER_FIXTURE_NOT_FULLSTACK',...boxes,errors,modelLoads,blockedExternal})
 await context.close()
}
await writeFile(out+'/results.json',JSON.stringify({status:phase==='before'?'OBSERVED':'PASS',phase,cases:evidence},null,2));console.log(JSON.stringify({phase,status:'COMPLETE',cases:evidence}))

}

// Product data intentionally includes one long native-select option.
const sellerProductOccasions = [
  'Sinh nhật', 'Kỷ niệm', 'Tân gia', 'Chúc mừng', 'Tình yêu',
  'Hoa mừng khai trương và kỷ niệm thành lập với bạn bè thân yêu',
]
const longSellerOccasion = sellerProductOccasions.at(-1)
const sellerProducts = Array.from({ length: 7 }, (_, index) => ({
  id: 101 + index,
  shop_id: 51,
  name: 'Bó hồng TEST ' + (index + 1),
  occasion: sellerProductOccasions[index % sellerProductOccasions.length],
  status: 'ACTIVE',
  base_price: 200000,
  image_urls: [],
  video_urls: [],
  options: [],
  variants: [{
    id: 201 + index, name: 'Mẫu TEST', sku: 'TEST-' + (201 + index),
    price: 200000, stock_quantity: 5, sellable_stock_quantity: 5,
    is_active: true, availability_type: 'IN_STOCK', image_urls: [],
  }],
}))
const sellerProductReads = {
  '/api/v1/auth/me': { id: 3, role: 'SELLER', full_name: 'SELLER TEST', email: 'seller@example.invalid' },
  '/api/v1/storefront-mode': {
    demo_read_only: false,
    operations: { operational_guard: true, cod_checkout: true, financial_decisions: false, wallet_spending: false },
  },
  '/api/v1/seller/shop': {
    id: 51, name: 'Vườn TEST', city: 'Hồ Chí Minh', district: 'Quận 1',
    status: 'ACTIVE', featured_product_ids: [], promo_banners: [], image_urls: [],
  },
  '/api/v1/seller/products': sellerProducts,
  '/api/v1/seller/orders': [],
  '/api/v1/seller/categories': [{ id: 1, name: 'Hoa TEST' }],
}

async function sellerProductViewport(page) {
  return page.evaluate(async () => {
    await document.fonts.ready
    for (let frame = 0; frame < 3; frame += 1) {
      await new Promise(resolve => requestAnimationFrame(resolve))
    }
    return { viewportWidth: innerWidth, viewportHeight: innerHeight, documentWidth: document.documentElement.scrollWidth }
  })
}

export async function verifySellerProductWorkspace(browser, origin, out) {
  const target = new URL(origin)
  assert(['localhost', '127.0.0.1', '[::1]'].includes(target.hostname), 'Seller fixture requires a local frontend')
  assert.equal(longSellerOccasion.length, 61)
  await mkdir(out, { recursive: true })
  const results = []

  for (const [width, height] of [[954, 686], [390, 844], [1280, 800]]) {
    const context = await browser.newContext({ viewport: { width, height }, serviceWorkers: 'block' })
    const page = await context.newPage()
    const result = { width, height, status: 'FAIL', writes: [], pageErrors: [] }
    page.setDefaultTimeout(12000)
    page.on('pageerror', error => result.pageErrors.push(error.message))
    await context.route('**/*', route => {
      const request = route.request()
      const url = new URL(request.url())
      if (request.method() !== 'GET') {
        result.writes.push({ method: request.method(), path: url.pathname })
        return route.abort()
      }
      if (url.origin !== target.origin) return route.abort()
      const path = url.pathname
      if (!path.startsWith('/api/v1/')) return route.continue()
      if (Object.hasOwn(sellerProductReads, path)) return route.fulfill({ json: sellerProductReads[path] })
      if (/^\/api\/v1\/(?:notifications|conversations)(?:\/|$)/.test(path)) return route.fulfill({ json: [] })
      return route.fulfill({ status: 503, json: { detail: 'Nguồn TEST tạm thời chưa sẵn sàng' } })
    })

    try {
      await page.goto(new URL('/seller?tab=products', target).href)
      const panel = page.locator('.productManagerShell')
      await panel.getByRole('heading', { name: 'Sản phẩm của shop', exact: true }).waitFor()
      const mobile = width === 390
      const rows = panel.locator(mobile ? '.sellerProductMobileGrid .sellerProductCard' : '.sellerProductTable tbody tr')
      await rows.first().waitFor()
      assert.equal(await rows.count(), 7)
      result.initial = await sellerProductViewport(page)
      assert.equal(result.initial.viewportWidth, width)
      assert.equal(result.initial.viewportHeight, height)
      assert(result.initial.documentWidth <= width, 'Seller Products exceeds the document viewport')

      const category = panel.getByRole('combobox', { name: 'Danh mục/dịp', exact: true })
      const options = await category.getByRole('option').allTextContents()
      const index = options.indexOf(longSellerOccasion)
      assert.equal(options.length, 7)
      assert(index > 0, 'The long occasion must be retained as an option')

      if (!mobile) {
        const region = panel.getByRole('region', { name: 'Danh sách sản phẩm', exact: true })
        assert.equal(await region.getByRole('columnheader', { name: 'Thao tác', exact: true }).count(), 1)
        await region.focus()
        result.table = await region.evaluate(element => ({
          focused: document.activeElement === element,
          width: element.clientWidth,
          contentWidth: element.scrollWidth,
          scrollLeft: element.scrollLeft,
        }))
        assert(result.table.focused, 'The product table region must be focusable by keyboard')
        if (width === 954) assert(result.table.contentWidth > result.table.width, 'The 954px fixture must exercise table scrolling')
        if (result.table.contentWidth > result.table.width) {
          await page.keyboard.press('ArrowRight')
          await page.waitForFunction(start => document.querySelector('.sellerProductTableWrap').scrollLeft > start,
            result.table.scrollLeft)
          result.table.scrollLeftAfterArrowRight = await region.evaluate(element => element.scrollLeft)
        }
      } else {
        assert.equal(await panel.getByRole('region', { name: 'Danh sách sản phẩm', exact: true }).count(), 0)
      }

      await category.focus()
      await page.keyboard.press('Home')
      for (let option = 0; option < index; option += 1) await page.keyboard.press('ArrowDown')
      assert.equal(await category.inputValue(), longSellerOccasion)
      assert.equal(await rows.count(), 1, 'The keyboard-selected occasion must filter the product results')
      result.filtered = await sellerProductViewport(page)
      assert(result.filtered.documentWidth <= width, 'The long selected option exceeds the document viewport')
      await panel.scrollIntoViewIfNeeded()
      await page.screenshot({ path: join(out, 'seller-products-' + width + '.png'), animations: 'disabled' })
      await panel.getByRole('button',{name:'Thêm sản phẩm',exact:true}).click()
      const preview=page.locator('.editorSummaryMeta b')
      await preview.waitFor()
      assert.equal(await preview.textContent(),'Chưa nhập giá hợp lệ')
      result.blankPricePreview=await preview.textContent()
      await page.screenshot({path:join(out,'seller-blank-price-'+width+'.png'),animations:'disabled'})
      assert.deepEqual(result.writes, [], 'Reading and filtering products must not send a mutation')
      assert.deepEqual(result.pageErrors, [])
      result.status = 'PASS'
    } catch (error) {
      result.error = error.message
      await page.screenshot({ path: join(out, 'seller-products-failed-' + width + '.png'), animations: 'disabled' }).catch(() => {})
    } finally {
      await context.close()
      results.push(result)
    }
  }

  await writeFile(join(out, 'results.json'), JSON.stringify({ scope: 'SYNTHETIC_SELLER_PRODUCTS_READ_ONLY', results }, null, 2))
  const failures = results.filter(result => result.status !== 'PASS')
  assert.deepEqual(failures.map(({ width, error }) => ({ width, error })), [], 'Seller Products responsive regressions failed')
}

export async function verifyNativeAssistantZoom(origin,out){
const temporary=await mkdtemp(join(tmpdir(),'flower-ui-zoom-'));const extension=join(temporary,'extension');await mkdir(out,{recursive:true});await mkdir(extension,{recursive:true});await writeFile(extension+'/manifest.json',JSON.stringify({manifest_version:3,name:'LOCAL TEST zoom controller',version:'1.0',permissions:['tabs'],background:{service_worker:'worker.js'}}));await writeFile(extension+'/worker.js','chrome.runtime.onInstalled.addListener(()=>{});')
const results=[]
try{
 for(const factor of [1,1.25,1.5]){
  const profile=join(temporary,'profile-'+factor)
  await mkdir(profile+'/Default',{recursive:true})
  const context=await chromium.launchPersistentContext(profile,{headless:true,executablePath:process.env.BROWSER_EXECUTABLE||chromium.executablePath(),viewport:null,ignoreDefaultArgs:['--disable-extensions'],args:['--window-size=1366,900','--disable-extensions-except='+extension,'--load-extension='+extension]})
  try{
   const page=context.pages()[0];page.setDefaultTimeout(10000)
   await page.route('**/*',route=>{
    const url=new URL(route.request().url())
    if(url.origin!==origin)return route.abort()
    const path=url.pathname
    if(!path.startsWith('/api/'))return route.continue()
    let json=[]
    if(path.endsWith('/auth/me'))json={id:2,role:'CUSTOMER',full_name:'Khách TEST',email:'fixture@example.invalid'}
    if(path.endsWith('/storefront-mode'))json={demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}}
    if(path.endsWith('/ai/capabilities'))json={local_visual_search:{enabled:true,descriptor:MODEL,dimensions:768,image_sent_to_provider:false,weights_bytes:63267466,download_required:true,requires_active_customer:true,species_recognition:false},external_vision:{enabled:false}}
    return route.fulfill({json})
   })
   await page.goto(origin+'/ai');
   const worker=context.serviceWorkers()[0]||await context.waitForEvent('serviceworker')
   const applied=await worker.evaluate(async ({factor,origin})=>{const tabs=await chrome.tabs.query({});const tab=tabs.find(t=>t.url?.startsWith(origin+'/'));if(!tab)throw Error('TEST tab not found');await chrome.tabs.setZoom(tab.id,factor);return chrome.tabs.getZoom(tab.id)},{factor,origin})
   await page.waitForFunction(factor=>Math.abs(devicePixelRatio-factor)<.02,factor)
   await page.getByLabel('Mô tả hoa muốn tìm').waitFor()
   await page.locator('input[type=file]').setInputFiles({name:'TEST.png',mimeType:'image/png',buffer:png})
   await page.getByLabel('Mô tả hoa muốn tìm').fill(Array.from({length:12},(_,i)=>'Nội dung TEST dòng '+i).join('\n'))
   await page.addScriptTag({content:await readFile(new URL('../node_modules/axe-core/axe.min.js',import.meta.url),'utf8')})
   // Sample a real route entrance frame deterministically. Waiting for the fade
   // to finish would hide the low-contrast controls seen during navigation.
   const entranceFrame=await page.evaluate(()=>document.getAnimations().filter(a=>a.effect?.target?.matches?.('main.aiPage')).map(a=>{
    a.pause();a.currentTime=140;return {animation:a.animationName,time:a.currentTime,opacity:getComputedStyle(a.effect.target).opacity}
   }))
   await writeFile(out+'/history-entrance-'+factor+'.json',JSON.stringify(entranceFrame))
   const historyAxe=await page.evaluate(async()=>(await axe.run('.recentChats')).violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.map(n=>n.target)})))
   await writeFile(out+'/history-axe-'+factor+'.json',JSON.stringify(historyAxe))
   const historyStyles=await page.locator('.recentHeader small,.recentEmpty>span').evaluateAll(elements=>elements.map(e=>({
    selector:e.matches('small')?'.recentHeader small':'.recentEmpty>span',
    color:getComputedStyle(e).color,background:getComputedStyle(e).backgroundColor,
    ancestors:[e,...function*(n){while(n.parentElement){n=n.parentElement;yield n}}(e)].map(n=>{
     const s=getComputedStyle(n);return {tag:n.tagName,className:typeof n.className==='string'?n.className:'',opacity:s.opacity,color:s.color,background:s.backgroundColor,animation:s.animationName}
    }),
   })))
   await writeFile(out+'/history-styles-'+factor+'.json',JSON.stringify(historyStyles,null,2))
   await page.screenshot({path:out+'/history-'+factor+'.png'})
   assert.deepEqual(historyAxe,[],'Visible history controls must pass accessibility at actual zoom')
   const historyButton=await page.locator('.recentHeader button').evaluate(e=>({label:e.textContent,color:getComputedStyle(e).color,background:getComputedStyle(e).backgroundColor}))
   const luminance=color=>{const channels=color.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);return channels[0]*.2126+channels[1]*.7152+channels[2]*.0722}
   const light=luminance(historyButton.color),background=luminance(historyButton.background)
   const contrast=(Math.max(light,background)+.05)/(Math.min(light,background)+.05)
   await writeFile(out+'/history-button-'+factor+'.json',JSON.stringify({...historyButton,contrast}))
   assert(contrast>=4.5,'New-conversation button text must remain visible at WCAG AA contrast')

   const observed=await page.evaluate(()=>{const c=document.querySelector('.chatInput').getBoundingClientRect(),m=document.querySelector('.chatBody').getBoundingClientRect();return {innerWidth,innerHeight,dpr:devicePixelRatio,visualScale:visualViewport.scale,overflow:document.documentElement.scrollWidth>innerWidth+1,composerBottom:c.bottom,messageHeight:m.height}})
   await writeFile(out+'/zoom-current.json',JSON.stringify({factor,applied,...observed}))
   const cdp=await context.newCDPSession(page)
   const screenshot=Buffer.from((await cdp.send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false,fromSurface:true})).data,'base64')
   await cdp.detach()
   assert(Math.abs(screenshot.readUInt32BE(16)-observed.innerWidth*observed.dpr)<=2,'Zoom screenshot must contain the whole physical viewport')
   assert(Math.abs(screenshot.readUInt32BE(20)-observed.innerHeight*observed.dpr)<=2,'Zoom screenshot height must match actual DPR')
   await writeFile(out+'/desktop-native-zoom-'+factor+'.png',screenshot)
   assert(Math.abs(observed.dpr-factor)<.02,'Requested desktop zoom must actually apply, not CSS/pinch emulation')
   assert.equal(observed.overflow,false);assert(observed.composerBottom<=observed.innerHeight+1);assert(observed.messageHeight>=60)

   results.push({factor,applied,...observed})
  }finally{await context.close()}
 }
 await writeFile(out+'/native-zoom.json',JSON.stringify({status:'PASS',scope:'HEADLESS_CHROMIUM_TABS_API_DESKTOP_ZOOM_NOT_PHYSICAL_DEVICE',results},null,2))
 console.log(JSON.stringify({status:'PASS',results}))
}finally{if(!temporary.startsWith(resolve(tmpdir())+'/')&&!temporary.startsWith(resolve(tmpdir())+'\\'))throw Error('Unexpected TEST profile path');await rm(temporary,{recursive:true,force:true})}
}

if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 const origin=process.env.COMMERCIAL_UI_ORIGIN||'http://127.0.0.1:5177'
 const out=resolve(process.env.COMMERCIAL_UI_EVIDENCE||'commercial-ui-evidence')
 const browser=await chromium.launch({headless:true,...(process.env.BROWSER_EXECUTABLE?{executablePath:process.env.BROWSER_EXECUTABLE}:{})})
 try{
  await verifyAssistantExperience(browser,origin,join(out,'assistant'))
  await verifyNativeAssistantZoom(origin,join(out,'zoom'))
  await verifyRoleCenters(browser,origin,join(out,'role-centers'),[360,390,768,1024,1280,1366,1920])
  await verifySellerProductWorkspace(browser,origin,join(out,'seller-products'))
 }finally{await browser.close()}
}
