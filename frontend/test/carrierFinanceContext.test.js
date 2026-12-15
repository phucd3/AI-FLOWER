import assert from 'node:assert/strict'
import test from 'node:test'
import {carrierFinanceContext as valid} from '../src/services/carrierFinanceContext.js'
const context=()=>({parcel_id:4,current_user_id:1,actor_role:'ADMIN',business_write_allowed:true,goods_cap_vnd:400000,freight_cap_vnd:60000,documents:[{id:'a'.repeat(32)}],cases:[{id:2,events:[{id:3,action:'RESOLVE',details:{outcome:'REFUND_AUTHORIZED',goods_vnd:0,freight_vnd:60000}}]}]})
test('carrier money forms require the actual Admin/parcel and complete finite source context',()=>{
  assert(valid(context(),4));assert(valid({...context(),business_write_allowed:false},'4'))
  for(const value of [null,[],{}, {...context(),parcel_id:5},{...context(),actor_role:'SELLER'},{...context(),current_user_id:0},{...context(),goods_cap_vnd:'400000'},{...context(),freight_cap_vnd:Infinity},{...context(),business_write_allowed:1}])assert.equal(valid(value,4),false)
})
test('malformed document/case/resolution payload fails closed instead of crashing the form',()=>{
  for(const documents of [null,[null],[{}],[{id:'../secret'}]])assert.equal(valid({...context(),documents},4),false)
  for(const cases of [null,[null],[{}],[{id:2,events:null}],[{id:2,events:[null]}],[{id:2,events:[{id:3,action:'RESOLVE',details:null}]}],[{id:2,events:[{id:3,action:'RESOLVE',details:{outcome:'REFUND_AUTHORIZED',goods_vnd:0}}]}]])assert.equal(valid({...context(),cases},4),false)
})
