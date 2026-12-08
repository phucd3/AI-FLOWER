import test from 'node:test'
import assert from 'node:assert/strict'
import { imagePixels, normalizedImageVector, matchesLocalImageModel, LOCAL_IMAGE_MODEL } from '../src/utils/localImageModel.js'

test('pinned image namespace rejects other dimensions/model versions', () => {
  assert(matchesLocalImageModel(LOCAL_IMAGE_MODEL))
  for (const key of Object.keys(LOCAL_IMAGE_MODEL)) assert(!matchesLocalImageModel({ ...LOCAL_IMAGE_MODEL, [key]: 'other' }))
})
test('image preprocessing uses RGB planar normalized pixels and white alpha compositing', () => {
  const red = imagePixels(new Uint8ClampedArray([255,0,0,255]),1,1)
  assert.equal(red.length,3*224*224)
  assert.equal(red[0],1); assert.equal(red[224*224],-1); assert.equal(red[2*224*224],-1)
  const transparent = imagePixels(new Uint8ClampedArray([255,0,0,0]),1,1)
  assert(transparent.every(x => x === 1))
  assert.throws(() => imagePixels([],1,1))
  assert.throws(() => imagePixels([],0,0))
})
test('image vector rejects invalid/zero values and returns finite unit norm', () => {
  const vector = normalizedImageVector([3,4,...Array(766).fill(0)])
  assert.equal(vector[0],.6); assert.equal(vector[1],.8)
  assert.throws(() => normalizedImageVector(Array(768).fill(0)))
  assert.throws(() => normalizedImageVector([NaN,...Array(767).fill(0)]))
  assert.throws(() => normalizedImageVector(Array(767).fill(1)))
})
