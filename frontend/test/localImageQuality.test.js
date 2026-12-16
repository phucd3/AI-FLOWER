import test from 'node:test'
import assert from 'node:assert/strict'
import { imageQuality, validateLocalImageBytes } from '../src/utils/localImageQuality.js'
test('quality gate rejects tiny or blank transparent inputs without using color as domain',()=>{
 assert.equal(imageQuality(new Uint8ClampedArray(8*8*4),8,8).image_status,'LOW_QUALITY_IMAGE')
 assert.equal(imageQuality(new Uint8ClampedArray(64*64*4),64,64).image_status,'LOW_QUALITY_IMAGE')
 const pixels=new Uint8ClampedArray(64*64*4)
 for(let i=0;i<pixels.length;i+=4){pixels[i]=(i/4)%2?255:0;pixels[i+3]=255}
 assert.equal(imageQuality(pixels,64,64),null)
})

test('byte validation rejects MIME spoofing and animated WebP before model execution',()=>{
 assert.throws(()=>validateLocalImageBytes(new Uint8Array([255,216,255]),'image/png'))
 const webp=new Uint8Array(22);webp.set([...Buffer.from('RIFF')],0);webp.set([...Buffer.from('WEBPANIM')],8);new DataView(webp.buffer).setUint32(16,2,true)
 assert.throws(()=>validateLocalImageBytes(webp,'image/webp'),/ảnh tĩnh/)
})
