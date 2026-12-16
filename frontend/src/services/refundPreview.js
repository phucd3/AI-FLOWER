export const refundSelection=quantities=>Object.entries(quantities).filter(([,v])=>v!==''&&Number(v)!==0).map(([id,v])=>({item_id:Number(id),quantity:Number(v)})).sort((a,b)=>a.item_id-b.item_id)
// Validate Backend facts; never compute refund prices or commission here.
export function validRefundPreview(value,lines){
 const whole=n=>Number.isSafeInteger(n)&&n>=0
 if(!value||!whole(value.goods_vnd)||!whole(value.seller_share_vnd)||value.seller_share_vnd>value.goods_vnd||!Array.isArray(value.refund_lines)||!Array.isArray(value.unit_allocation))return false
 if(lines.some(l=>!Number.isSafeInteger(l.item_id)||l.item_id<=0||!Number.isSafeInteger(l.quantity)||l.quantity<=0))return false
 const expected=new Map(lines.map(l=>[l.item_id,l.quantity]));if(expected.size!==lines.length||value.refund_lines.length!==lines.length||value.unit_allocation.length!==lines.length)return false
 const seen=new Set();for(const l of value.refund_lines){if(!l||seen.has(l.item_id)||expected.get(l.item_id)!==l.quantity||!whole(l.goods_vnd))return false;seen.add(l.item_id)}
 return value.refund_lines.reduce((sum,l)=>sum+l.goods_vnd,0)===value.goods_vnd&&value.unit_allocation.every(r=>r&&expected.has(r.item_id)&&expected.get(r.item_id)===r.quantity&&['item_id','quantity','cash_vnd','cash_commission_vnd','funding_commission_vnd','commission_vnd','seller_recovery_vnd','seller_discount_vnd','platform_voucher_vnd','loyalty_vnd','budget_seller_vnd','budget_platform_vnd'].every(key=>whole(r[key]))&&value.refund_lines.find(line=>line.item_id===r.item_id)?.goods_vnd===r.cash_vnd)&&new Set(value.unit_allocation.map(r=>r.item_id)).size===lines.length
}
