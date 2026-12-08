import assert from 'node:assert/strict'
import { mkdir,readFile,writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'
import { LOCAL_IMAGE_MODEL,MODEL_URL,MODEL_BYTES } from '../src/utils/localImageModel.js'

const folder='C:/AI-FLOWER.tmp/live-ux-ai-upgrade'
const origin=process.env.LOCAL_IMAGE_TEST_ORIGIN || 'http://127.0.0.1:18680'
await mkdir(folder+'/ai-browser',{recursive:true})
const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const proof=[]
try {
 for(const width of [390,1440]) {
  const context=await browser.newContext({viewport:{width,height:950}})
  const page=await context.newPage(),errors=[],posts=[]
  let quotaDenied=false
  page.on('pageerror',error=>errors.push(error.message))
  await page.route(MODEL_URL,route=>route.fulfill({path:folder+'/siglip2-model/vision_model_q4.onnx',contentType:'application/octet-stream',headers:{'Access-Control-Allow-Origin':'*'}}))
  await page.route('**/api/v1/**',async route=>{
   const request=route.request(),path=new URL(request.url()).pathname
   const ok=json=>route.fulfill({json})
   if(path.endsWith('/auth/me'))return ok({id:2,role:'CUSTOMER',full_name:'Khách TEST',email:'fixture@example.invalid'})
   if(path.endsWith('/storefront-mode'))return ok({demo_read_only:false})
   if(path.endsWith('/ai/capabilities'))return ok({local_visual_search:{enabled:true,descriptor:LOCAL_IMAGE_MODEL,dimensions:768,image_sent_to_provider:false,download_required:true,weights_bytes:MODEL_BYTES,requires_active_customer:true,species_recognition:false},external_vision:{enabled:false,requires_explicit_consent:true}})
   if(path.endsWith('/ai/image-search')){
    assert.equal(request.method(),'POST')
    const body=request.postData()
    assert(body.includes('name="local_embedding"')&&body.includes('name="local_model"'))
    assert(!body.includes('filename=')&&!body.includes('name="file"')&&!body.includes('data:image/')&&!body.includes('blob:'))
    posts.push({path,file:false,local_vector:true})
    if(quotaDenied)return route.fulfill({status:429,json:{detail:'TEST quota reached'},headers:{'Retry-After':'120'}})
    return ok({reply:'Ảnh sản phẩm có đặc điểm thị giác tương tự; chưa xác nhận loại hoa.',intent:'NO_MATCH',retrieval_mode:'local_image_similarity',products:[],suggestions:[],vision_status:'similarity_only'})
   }
   if(request.method()!=='GET')throw new Error('Unexpected TEST write '+path)
   if(path.endsWith('/cart'))return ok({items:[]})
   return ok([])
  })
  await page.goto(origin+'/ai')
  await page.getByLabel('Mô tả hoa muốn tìm').waitFor()
  await page.locator('input[type=file]').setInputFiles(folder+'/vision-holdout/roses-01.jpg')
  const button=page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true})
  await button.waitFor();assert(await button.isDisabled())
  await page.getByRole('checkbox').check()
  await page.screenshot({path:folder+`/ai-browser/consent-${width}.png`})
  await button.click()
  await page.getByText('Ảnh sản phẩm có đặc điểm thị giác tương tự; chưa xác nhận loại hoa.',{exact:true}).waitFor({timeout:30000})
  assert.equal(posts.length,1)
  await page.getByText('Ảnh tương đồng trên thiết bị · chưa xác nhận loại hoa',{exact:true}).waitFor()
  const storage=await page.evaluate(()=>localStorage.getItem('flowerai_ai_history_v1'))
  assert(!storage.includes('blob:')&&!storage.includes('data:image')&&!storage.includes('local_embedding'))
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:folder+`/ai-browser/result-${width}.png`})
  await page.addScriptTag({content:await readFile(new URL('../node_modules/axe-core/axe.min.js',import.meta.url),'utf8')})
  const violations=await page.evaluate(async()=>(await window.axe.run('.assistant-ui')).violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.map(n=>({target:n.target,summary:n.failureSummary}))})))
  assert.deepEqual(violations,[])
  quotaDenied=true
  await page.locator('input[type=file]').setInputFiles(folder+'/vision-holdout/roses-01.jpg')
  await button.click()
  await page.getByText('Đã đạt giới hạn lượt tìm kiếm. Bạn có thể tìm bằng mô tả và thử lại sau.',{exact:true}).waitFor({timeout:30000})
  assert.equal(posts.length,2)
  // Cancel terminates the CPU worker before any new catalog request.
  await button.click()
  await page.getByRole('button',{name:'Dừng xử lý ảnh',exact:true}).click()
  assert(await button.isEnabled())
  assert.equal(posts.length,2)
  assert.deepEqual(errors,[])
  proof.push({width,actual_browser_cpu:true,photo_sent_to_provider:false,quota_error:true,cancel_before_request:true,posts,violations,runtime_errors:errors})
  await context.close()
 }
 await writeFile(folder+'/ai-browser/results.json',JSON.stringify(proof,null,2))
 console.log(JSON.stringify(proof))
}finally{await browser.close()}
