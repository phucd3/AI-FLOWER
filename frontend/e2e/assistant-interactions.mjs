import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {chromium} from 'playwright'
import {LOCAL_IMAGE_MODEL,MODEL_BYTES} from '../src/utils/localImageModel.js'

const [executablePath,origin='http://127.0.0.1:5239',out='output/assistant-interactions']=process.argv.slice(2)
assert(executablePath && /^http:\/\/127\.0\.0\.1:\d+$/.test(origin))
await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath,args:['--no-proxy-server']})
const results=[]
const expectedResourceFailures=[]
let lastPage
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4cOIMAAUwAoVf9Uo9AAAAAElFTkSuQmCC','base64')
try {
 for (const mode of ['widget','full']) {
  const page=await browser.newPage({viewport:{width:390,height:844}})
  lastPage=page
  const errors=[],unexpectedWrites=[]
  let responseMode='success',imageRequests=0
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',m=>{
    if(!['error','warning'].includes(m.type()))return
    if(m.type()==='error' && m.location().url===origin+'/api/v1/ai/search'
      && /^Failed to load resource: the server responded with a status of (429|500) \(/.test(m.text())){
      expectedResourceFailures.push({mode,url:m.location().url,message:m.text()});return
    }
    errors.push(m.type()+': '+m.text())
  })
  await page.addInitScript(({model})=>{
    window.fixtureWorkerMode='ok'
    window.Worker=class {
      terminate(){this.stopped=true}
      postMessage(){setTimeout(()=>{
        if(this.stopped)return
        this.onmessage?.({data:{status:{text:'Đang tải mô hình TEST',phase:'download',loaded:100,total:1000}}})
        if(window.fixtureWorkerMode==='pending')return
        this.onmessage?.({data:window.fixtureWorkerMode==='error'?{error:'Synthetic model failure'}:
          {vector:[1,...Array(767).fill(0)],model}})
      },20)}
    }
  },{model:LOCAL_IMAGE_MODEL})
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url())
    if(url.origin!==origin)return route.fulfill({status:200,body:'',contentType:'text/css'})
    if(!url.pathname.startsWith('/api/'))return route.continue()
    if(url.pathname.endsWith('/auth/me'))return route.fulfill({json:{id:7,role:'CUSTOMER',full_name:'Khách TEST'}})
    if(url.pathname.endsWith('/storefront-mode'))return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}}})
    if(url.pathname.endsWith('/ai/capabilities'))return route.fulfill({json:{local_visual_search:{enabled:true,dimensions:768,image_sent_to_provider:false,species_recognition:false,requires_active_customer:true,download_required:true,weights_bytes:MODEL_BYTES,descriptor:LOCAL_IMAGE_MODEL}}})
    if(url.pathname.endsWith('/ai/image-search')){
      imageRequests++
      assert(!request.postDataBuffer().includes(Buffer.from('filename=')),'No uploaded image bytes or filename')
      return route.fulfill({json:{reply:'Chưa đủ bằng chứng để xác định mẫu trùng khớp.',products:[],intent:'NO_MATCH',vision_status:'NO_MATCH'}})
    }
    if(url.pathname.endsWith('/ai/search')){
      if(responseMode==='pending')return
      if(responseMode==='429'||responseMode==='500')return route.fulfill({status:Number(responseMode),json:{detail:'Lỗi TEST'},headers:{'Retry-After':'60'}})
      return route.fulfill({json:{reply:'Không có mẫu đạt đủ điều kiện TEST.',products:[],intent:'NO_MATCH'}})
    }
    if(request.method()!=='GET'){unexpectedWrites.push(url.pathname);return route.abort()}
    return route.fulfill({json:url.pathname.endsWith('/cart')?{items:[]}:[]})
  })
  await page.goto(`${origin}/e2e/assistant-layout-harness.html?mode=${mode}`)
  if(mode==='widget')await page.getByRole('button',{name:'Mở trợ lý AI',exact:true}).click()
  const input=page.getByRole('textbox',{name:'Mô tả hoa muốn tìm'})
  const check=async state=>{
    const geometry=await page.locator('.assistant-ui').evaluate(node=>{
      const bounds=s=>{const r=node.querySelector(s)?.getBoundingClientRect();return r?{top:r.top,bottom:r.bottom,height:r.height,left:r.left,right:r.right}:null}
      return {body:bounds('.chatBody'),composer:bounds('.assistantComposer'),panel:bounds('.chatPanel'),attachment:bounds('.assistantAttachment'),
        width:innerWidth,height:innerHeight,documentWidth:document.documentElement.scrollWidth,
        composerOverflow:getComputedStyle(node.querySelector('.assistantComposer')).overflowY}
    })
    assert(geometry.body.bottom<=geometry.composer.top+1,JSON.stringify({state,geometry}))
    assert(geometry.body.height>=48,JSON.stringify({state,geometry}))
    assert(geometry.panel.top>=-1&&geometry.panel.bottom<=geometry.height+1)
    assert(geometry.documentWidth<=geometry.width+1)
    assert.equal(geometry.composerOverflow,'visible')
    results.push({mode,state,...geometry})
  }
  await check('short-initial-with-quick-questions')
  const originalHeight=await input.evaluate(n=>n.getBoundingClientRect().height)
  await input.fill('Dòng một\nDòng hai\nDòng ba\nDòng bốn\nDòng năm\nDòng sáu\nDòng bảy')
  assert(await input.evaluate(n=>n.getBoundingClientRect().height)>originalHeight)
  await input.dispatchEvent('keydown',{key:'Enter',code:'Enter',isComposing:true})
  assert((await input.inputValue()).includes('Dòng một'),'Vietnamese IME Enter must not send')
  for(const status of ['429','500']){
    responseMode=status
    await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
    await page.getByRole('button',{name:'Thử lại',exact:true}).waitFor()
    await check('HTTP-'+status)
    await input.fill('Tìm bó hoa TEST')
  }
  responseMode='pending';await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
  await page.getByRole('button',{name:'Dừng phản hồi'}).click()
  await check('cancel-pending-network')
  responseMode='success';await input.fill('Không có mẫu phù hợp');await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
  await page.getByText('Không có mẫu đạt đủ điều kiện TEST.',{exact:true}).waitFor()
  await page.locator('input[type=file]').setInputFiles({name:'fixture.png',mimeType:'image/png',buffer:png})
  await page.getByRole('checkbox',{name:/Đồng ý tải mô hình/}).check()
  await check('attachment-and-consent')
  await page.evaluate(()=>{window.fixtureWorkerMode='pending'})
  await page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true}).click()
  await page.getByText('Đang tải mô hình TEST',{exact:true}).waitFor()
  await page.setViewportSize({width:390,height:460});await check('keyboard-height-with-model-loading')
  await page.getByRole('button',{name:'Dừng xử lý ảnh'}).click()
  await page.evaluate(()=>{window.fixtureWorkerMode='error'})
  await page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true}).click()
  await page.getByRole('button',{name:'Thử lại',exact:true}).waitFor()
  await check('model-error')
  await page.evaluate(()=>{window.fixtureWorkerMode='ok'})
  await page.getByRole('button',{name:'Thử lại',exact:true}).click()
  await page.getByText('Chưa đủ bằng chứng để xác định mẫu trùng khớp.',{exact:true}).waitFor()
  assert.equal(imageRequests,1)
  await check('image-no-match')
  assert.deepEqual(errors,[]);assert.deepEqual(unexpectedWrites,[])
  await page.screenshot({path:path.join(out,`${mode}-low-height.png`),fullPage:true})
  await page.close()
 }
 assert.equal(expectedResourceFailures.length,4,'Exactly two injected HTTP errors per mode must remain recorded')
 await fs.writeFile(path.join(out,'results.json'),JSON.stringify({scope:'Loopback mocked API/model; no provider or real financial transaction',results,expectedResourceFailures,unexpectedConsoleErrors:[]},null,2))
 console.log(`PASS ${results.length} interaction/layout observations`)
}catch(error){
 if(lastPage&&!lastPage.isClosed()){
   await lastPage.screenshot({path:path.join(out,'failure.png'),fullPage:true})
   const geometry=await lastPage.locator('.assistant-ui').evaluate(node=>Array.from(node.querySelectorAll('.chatMain,.chatBody,.assistantAttachment,.assistantComposer,.chatInput,textarea,.assistantFooter')).map(e=>({tag:e.className,rect:JSON.parse(JSON.stringify(e.getBoundingClientRect())),display:getComputedStyle(e).display,rows:getComputedStyle(e).gridTemplateRows,height:getComputedStyle(e).height,minHeight:getComputedStyle(e).minHeight})))
   await fs.writeFile(path.join(out,'failure.json'),JSON.stringify({message:error.message,geometry,results},null,2))
 }
 throw error
}finally{await browser.close()}
