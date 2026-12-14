import test from 'node:test'
import assert from 'node:assert/strict'
import {purchaseLimit,materialLabel} from '../src/utils/storefrontProduct.js'
import {cartLineStatus} from '../src/utils/cartCheckout.js'
import {getAIEligibility} from '../src/utils/aiEligibility.js'

test('dated sale stock bounds card and cart consistently',()=>{
 const variant={availability_type:'SAME_DAY',stock_quantity:2,is_active:true}
 assert.equal(purchaseLimit(variant),2)
 assert.equal(cartLineStatus({quantity:2,selectedVariant:variant}).canCheckout,true)
 assert.equal(cartLineStatus({quantity:3,selectedVariant:variant}).canCheckout,false)
 assert.equal(cartLineStatus({quantity:1,selectedVariant:{...variant,stock_quantity:0}}).canCheckout,false)
})
for(const mode of ['SAME_DAY','MADE_TO_ORDER'])test('AI admits only complete API confirmation for '+mode,()=>{
 const product={eligibility_status:mode,eligible_to_order:true,requested_quantity:1,requested_unit:'bouquets',selected_variant_id:7,selected_variant_order_quantity:1}
 const selection={variantId:7,quantity:1,unit:'bouquets'}
 assert.equal(getAIEligibility(product,selection).canAddToCart,true)
 assert.equal(getAIEligibility({...product,eligible_to_order:false},selection).canAddToCart,false)
 assert.equal(getAIEligibility(product,{...selection,quantity:2}).canAddToCart,false)
})

test('unknown material never becomes fresh',()=>{assert.equal(materialLabel(null),'Chưa phân loại');assert.equal(materialLabel('WAX'),'Hoa sáp')})

test('inherited property names are not material labels',()=>{for(const value of ['constructor','__proto__','toString'])assert.equal(materialLabel(value),'Chưa phân loại')})
