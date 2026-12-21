import assert from 'node:assert/strict'
import { LOCAL_IMAGE_MODEL, MODEL_BYTES, MODEL_URL } from '../src/utils/localImageModel.js'

// UI-only fault fixture: substitute only the browser embedding boundary and
// catalog response. Real CPU/model quality is measured by the separate pinned
// image benchmarks; this fixture makes no such quality claim or provider call.
export async function installCommercialImageFixture(page, reply) {
  const vector=Array.from({length:768},(_,i)=>i===0?1:0)
  let attempts=0,modelDownloads=0
  await page.addInitScript(({model,vector})=>{
    const NativeWorker=globalThis.Worker
    globalThis.__imageFixtureStarts=0
    globalThis.Worker=class {
      constructor(url,options){
        if(!/\/assets\/localImage\.worker-[a-zA-Z0-9_-]+\.js$/.test(new URL(url,location.href).pathname))return new NativeWorker(url,options)
        globalThis.__imageFixtureStarts++;this.closed=false
      }
      postMessage(data){
        if(!(data.file instanceof File))throw new Error('Expected local TEST image')
        queueMicrotask(()=>{if(!this.closed)this.onmessage?.({data:{model,vector}})})
      }
      terminate(){this.closed=true}
    }
  },{model:LOCAL_IMAGE_MODEL,vector})
  await page.route(MODEL_URL,route=>{modelDownloads++;return route.abort()})
  await page.route('**/api/v1/ai/capabilities',route=>route.fulfill({json:{local_visual_search:{
    enabled:true,descriptor:LOCAL_IMAGE_MODEL,dimensions:768,image_sent_to_provider:false,
    download_required:true,weights_bytes:MODEL_BYTES,requires_active_customer:true,species_recognition:false,
  },external_vision:{enabled:false,requires_explicit_consent:true}}}))
  await page.route('**/api/v1/ai/image-search',async route=>{
    const request=route.request(),body=request.postDataBuffer().toString('utf8')
    assert.equal(request.method(),'POST')
    assert(body.includes('name="local_embedding"')&&body.includes(JSON.stringify(vector)))
    assert(body.includes('name="local_model"')&&body.includes(JSON.stringify(LOCAL_IMAGE_MODEL)))
    assert(!body.includes('filename=')&&!body.includes('name="file"')&&!body.includes('data:image/')&&!body.includes('blob:'))
    const fields=await new Response(request.postDataBuffer(),{headers:{'Content-Type':request.headers()['content-type']}}).formData()
    assert.deepEqual([...fields.keys()].sort(),['conversation','local_embedding','local_model'])
    const embedding=JSON.parse(fields.get('local_embedding'))
    assert.equal(embedding.length,768);assert(embedding.every(Number.isFinite))
    assert(Math.abs(Math.hypot(...embedding)-1)<.001)
    assert.deepEqual(JSON.parse(fields.get('local_model')),LOCAL_IMAGE_MODEL)
    const conversation=JSON.parse(fields.get('conversation'))
    assert(conversation.some(row=>row.role==='user'&&row.content==='Hoa tặng mẹ dưới 500.000 ₫'))
    attempts++
    assert(attempts<=2,'Only the initial attempt and explicit retry are allowed')
    return attempts===1?route.fulfill({status:503,json:{detail:'Fixture temporary error'}})
      :route.fulfill({json:{...reply,reply:'Kết quả ảnh tương đồng TEST',retrieval_mode:'local_image_similarity',
        image_status:'HIGH_CONFIDENCE_SIMILAR',vision_status:'HIGH_CONFIDENCE_SIMILAR'}})
  })
  return async()=>({attempts,modelDownloads,workerStarts:await page.evaluate(()=>globalThis.__imageFixtureStarts)})
}

export async function verifyCommercialImageRetry(page,counters){
  const search=page.getByRole('button',{name:'Tìm ảnh tương đồng',exact:true})
  await search.waitFor();assert(await search.isDisabled())
  assert.deepEqual(await counters(),{attempts:0,modelDownloads:0,workerStarts:0})
  await page.locator('.localImageConsent input[type=checkbox]').check()
  assert(await search.isEnabled())
  const [failure]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname==='/api/v1/ai/image-search'),search.click()])
  assert.equal(failure.status(),503)
  const retry=page.getByRole('button',{name:'Thử lại',exact:true});await retry.waitFor()
  assert.deepEqual(await counters(),{attempts:1,modelDownloads:0,workerStarts:1})
  const [success]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname==='/api/v1/ai/image-search'),retry.click()])
  assert.equal(success.status(),200)
  assert.equal((await success.json()).retrieval_mode,'local_image_similarity')
  await page.getByText('Kết quả ảnh tương đồng TEST',{exact:true}).waitFor()
  await page.getByText('Tìm hoa tương tự ảnh này',{exact:true}).waitFor()
  assert.equal(await page.getByText('Tìm hoa tương tự ảnh này',{exact:true}).count(),1)
  assert.equal(await page.getByText(/Dịch vụ tìm ảnh chưa sẵn sàng/u).count(),0)
  await page.getByText('Ảnh tương đồng trên thiết bị · chưa xác nhận loại hoa',{exact:true}).waitFor()
  assert.deepEqual(await counters(),{attempts:2,modelDownloads:0,workerStarts:2})
}
