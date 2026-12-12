import assert from 'node:assert/strict'
import test from 'node:test'
import { SELLER_WORKSPACES, ADMIN_WORKSPACES, workspaceGroups, workspaceTab, workspaceParams,
  durationMinutes, filterOrderRows, sellerFinanceSnapshot, recordActionAvailable, overdueLabel } from '../src/utils/roleWorkspace.js'

test('Role workspaces retain every original function, separate MIS and filter environment-only panels', () => {
  const seller = workspaceGroups(SELLER_WORKSPACES, true).flatMap(group => group.items.map(item => item.key))
  assert.deepEqual(new Set(seller), new Set(['overview','shop','products','inventory','orders','incidents','finance','crm','settings','copilot','vouchers']))
  const admin = workspaceGroups(ADMIN_WORKSPACES, true).flatMap(group => group.items.map(item => item.key))
  assert.deepEqual(new Set(admin), new Set(['overview','incidents','deliveries','drivers','wallets','sellerFinance','crm','orders','reviews','onboarding','catalogCategories','users','mis','copilot','system','vouchers']))
  assert(!workspaceGroups(ADMIN_WORKSPACES, false).flatMap(group => group.items).some(item => item.key === 'system'))
  assert.deepEqual(workspaceGroups(ADMIN_WORKSPACES,false).flatMap(group=>group.items.map(item=>item.key)),['overview','deliveries','drivers','orders','reviews','onboarding','sellerFinance','wallets','mis','copilot','users'])
  assert(!workspaceGroups(SELLER_WORKSPACES, false).flatMap(group => group.items).some(item => item.key === 'crm'))
  assert(!workspaceGroups(SELLER_WORKSPACES, false).flatMap(group => group.items).some(item => item.key === 'vouchers'))
  assert(!workspaceGroups(ADMIN_WORKSPACES, true, ['onboarding']).flatMap(group => group.items).some(item => item.key === 'onboarding'))
})
test('URL navigation validates workspace, preserves independent filters and clears obsolete actions', () => {
  const groups = workspaceGroups(SELLER_WORKSPACES, true)
  assert.equal(workspaceTab(new URLSearchParams('tab=untrusted'), groups), 'overview')
  assert.equal(workspaceTab(new URLSearchParams('tab=inventory'), groups), 'inventory')
  const original = new URLSearchParams('tab=products&orders_q=Hồng&orders_status=DELIVERED&action=add&incident=4&case=secret&parcel=6')
  const next = workspaceParams(original, 'orders')
  assert.deepEqual([...next.keys()].sort(), ['orders_q','orders_status','tab'])
  assert.equal(next.get('orders_q'), 'Hồng')
  assert.equal(original.get('action'), 'add', 'source search params must remain immutable')
  assert.equal(workspaceParams(next, 'overview').get('tab'), null)
})
test('Duration is readable in days, hours and minutes without converting unknown values to zero', () => {
  assert.equal(durationMinutes(3001), '2 ngày 2 giờ 1 phút')
  assert.equal(durationMinutes(60), '1 giờ')
  assert.equal(durationMinutes(0.5), 'Dưới 1 phút')
  assert.equal(durationMinutes(-75), '1 giờ 15 phút')
  for (const value of [undefined, null, '', NaN, Infinity, 'not time']) assert.equal(durationMinutes(value), 'Chưa xác định')
  assert.equal(overdueLabel({ sla:{sla_end_at:'2026-12-08T08:00:00+07:00'} }, new Date('2026-12-10T10:01:00+07:00')), 'Quá hạn 2 ngày 2 giờ 1 phút')
})
test('Order search combines Vietnamese text, product, ID and status without widening exact status', () => {
  const rows = [{id:4,order_code:'TEST-4',customer_name:'Đặng An',status:'DELIVERED',items:[{product_name:'Hồng nhung'}]},
    {id:7,customer_name:'Lan',status:'PREPARING'}]
  assert.deepEqual(filterOrderRows(rows,'dang','DELIVERED').map(row=>row.id), [4])
  assert.deepEqual(filterOrderRows(rows,'hong').map(row=>row.id), [4])
  assert.deepEqual(filterOrderRows(rows,'7','PREPARING').map(row=>row.id), [7])
  assert.deepEqual(filterOrderRows(rows,'dang','PREPARING'), [])
})
test('Finance snapshots distinguish expected, authoritative settlement and unresolved delivered orders', () => {
  const rows = [{status:'PREPARING',seller_payout:'100000'}, {status:'DELIVERED',seller_payout:200000,payment_status:'PAID'},
    {status:'DELIVERED',seller_payout:900000,settled_revenue:'150000'}, {status:'CANCELLED',seller_payout:700000},
    {status:'DELIVERED',seller_payout:500000,payment_status:'REFUNDED'}]
  assert.deepEqual(sellerFinanceSnapshot(rows,true), {expected:300000,settled:150000,unresolved:1})
  assert.deepEqual(sellerFinanceSnapshot([],true), {expected:0,settled:0,unresolved:0})
  assert.deepEqual(sellerFinanceSnapshot(rows,false), {expected:null,settled:null,unresolved:null})
  assert.equal(sellerFinanceSnapshot([{status:'PREPARING'}],true).expected,null)
  assert.equal(sellerFinanceSnapshot([{status:'PREPARING',seller_payout:''}],true).expected,null)
})
test('Guarded actions require ready mode and explicit Backend capability; IDs cannot unlock historical rows', () => {
  const mode = {demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}}
  const row = {id:999999,operations:{can_dispatch:true}}
  assert.equal(recordActionAvailable(true,mode,'ready',row,'can_dispatch'),true)
  assert.equal(recordActionAvailable(true,mode,'ready',{id:999999},'can_dispatch'),false)
  assert.equal(recordActionAvailable(true,mode,'loading',row,'can_dispatch'),false)
  assert.equal(recordActionAvailable(true,{...mode,demo_read_only:true},'ready',row,'can_dispatch'),false)
  assert.equal(recordActionAvailable(true,{...mode,operations:{}},'ready',row,'can_dispatch'),false)
  assert.equal(recordActionAvailable(true,{...mode,operations:{operational_guard:true,cod_checkout:false}},'ready',row,'can_dispatch'),false)
  assert.equal(recordActionAvailable(false,null,'not-applicable',null,'can_dispatch'),true)
})
