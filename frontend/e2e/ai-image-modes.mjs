import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { pathToFileURL } from 'node:url'

const descriptor = { model_id:'onnx-community/siglip2-base-patch16-224-ONNX',model_revision:'dedd1e35000301332db9d8d769b3c0f9d5af72ad',weights_sha256:'03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa',preprocessing_version:'siglip2-rgb-bilinear224-mean05-std05-v1' }

// Actual rendered UI with synthetic, intercepted TEST API responses only.
// Commercial checks stop before model consent, so no provider/model download occurs.
export async function verifyAIImageMode(browser, origin, mode, directory) {
  assert(['academic','commercial'].includes(mode))
  assert(['127.0.0.1','localhost'].includes(new URL(origin).hostname))
  await mkdir(directory,{recursive:true})
  const results=[]
  for(const width of [390,1440]) for(const enabled of mode==='commercial'?[true,false]:[false]) {
    const context=await browser.newContext({viewport:{width,height:950}}),page=await context.newPage()
    const errors=[], external=[];let imageCalls=0,capabilityCalls=0
    page.setDefaultTimeout(5000)
    page.on('pageerror',error=>errors.push(error.name))
    await page.route('**/*',route=>{
      const url=new URL(route.request().url())
      if(url.origin!==new URL(origin).origin){
        // Existing public font imports are blocked too; they are unrelated to
        // image/model processing. Every other outbound request fails the test.
        if(!['fonts.googleapis.com','fonts.gstatic.com'].includes(url.hostname))external.push(url.origin)
        return route.abort()
      }
      return route.fallback()
    })
    await page.route('**/api/v1/**',route=>{
      const request=route.request(),path=new URL(request.url()).pathname.slice(7)
      const ok=json=>route.fulfill({json})
      if(path==='/auth/me')return ok({id:7,role:'CUSTOMER',full_name:'Academic image TEST',email:'fixture@example.invalid'})
      if(path==='/storefront-mode')return ok({demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}})
      if(path==='/cart')return ok({items:[]})
      if(path==='/ai/capabilities'){capabilityCalls++;return ok({local_visual_search:{enabled,descriptor,dimensions:768,image_sent_to_provider:false,download_required:true,weights_bytes:63267466,requires_active_customer:true,species_recognition:false},external_vision:{enabled:false,requires_explicit_consent:true}})}
      if(path==='/ai/search')return ok({reply:'Đã giữ ngân sách TEST.',products:[],retrieval_mode:'deterministic_fallback'})
      if(path==='/ai/image-search'){
        imageCalls++;assert.equal(mode,'academic','Commercial must not send raw image')
        assert.equal(request.method(),'POST')
        const body=request.postDataBuffer().toString('latin1')
        assert(body.includes('name="file"; filename="red-fixture.png"'))
        assert(body.includes('name="conversation"'))
        assert(body.includes('500000'))
        assert(!body.includes('local_embedding')&&!body.includes('local_model'))
        return ok({reply:'Kết quả màu ảnh Academic TEST.',products:[],retrieval_mode:'color_fallback'})
      }
      return ok([])
    })
    try {
      await page.goto(origin+'/ai')
      await page.getByRole('heading',{name:'Trợ lý chọn hoa',exact:true}).waitFor()
      const input=page.getByRole('textbox',{name:'Mô tả hoa muốn tìm',exact:true})
      await input.fill('Ngân sách 500000');await page.getByRole('button',{name:'Gửi câu hỏi',exact:true}).click()
      await page.getByText('Đã giữ ngân sách TEST.',{exact:true}).waitFor()
      const png=await page.evaluate(()=>{const canvas=document.createElement('canvas');canvas.width=canvas.height=32;const context=canvas.getContext('2d');context.fillStyle='#d52232';context.fillRect(0,0,32,32);return canvas.toDataURL('image/png').split(',')[1]})
      await page.locator('input[type="file"]').setInputFiles({name:'red-fixture.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')})
      if(mode==='academic'){
        const analyze=page.getByRole('button',{name:'Phân tích ảnh',exact:true})
        await analyze.waitFor();assert(!(await analyze.isDisabled()))
        assert.equal(await page.locator('.localImageConsent').count(),0)
        await analyze.click();await page.getByText('Kết quả màu ảnh Academic TEST.',{exact:true}).waitFor()
        await page.getByText('Gợi ý theo tông màu ảnh',{exact:true}).waitFor()
        assert.equal(imageCalls,1);assert.equal(capabilityCalls,0)
      }else{
        const search=page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true})
        await search.waitFor();assert(await search.isDisabled())
        assert.equal(await page.getByRole('button',{name:'Phân tích ảnh',exact:true}).count(),0)
        if(enabled){await page.getByRole('checkbox').waitFor();assert(!(await page.getByRole('checkbox').isChecked()))}
        else await page.getByText('Tìm ảnh hiện chưa sẵn sàng.',{exact:false}).waitFor()
        await input.press('Enter')
        await page.getByRole('alert').waitFor()
        assert.equal(imageCalls,0);assert(capabilityCalls>0)
      }
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false)
      assert.deepEqual(errors,[]);assert.deepEqual(external,[])
      await page.screenshot({path:`${directory}/${mode}-${enabled}-${width}.png`,fullPage:true})
      results.push({mode,width,localCapability:enabled,imageCalls,capabilityCalls,errors,external})
    }catch(error){await page.screenshot({path:`${directory}/${mode}-failure-${width}.png`,fullPage:true});throw error}
    finally{await context.close()}
  }
  await writeFile(`${directory}/${mode}-results.json`,JSON.stringify(results,null,2))
  return results
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  const {chromium}=await import('playwright');const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'})
  try{console.log(JSON.stringify(await verifyAIImageMode(browser,process.argv[2],process.argv[3],process.argv[4]),null,2))}finally{await browser.close()}
}
