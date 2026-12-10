import assert from 'node:assert/strict'
import test from 'node:test'
import { incidentBucket, filterIncidentRows, CASE_BUCKETS, isIncidentQueue } from '../src/utils/incidentQueueView.js'
import { termsNoticeSeen, markTermsNoticeSeen, TERMS_NOTICE_VERSION } from '../src/utils/termsNotice.js'

test('Queue buckets fail closed and preserve Backend states rather than inventing actionable states', () => {
  const allowed = { operations:{business_write_allowed:true}, pending:true }
  assert.equal(incidentBucket({id:99999,flags:['PENDING']}),'READ_ONLY')
  assert.equal(incidentBucket({...allowed,operations:{business_write_allowed:false},flags:['OVERDUE']}),'READ_ONLY')
  for (const [flags,bucket] of [[[],'PENDING'],[['WAIT_REVIEW'],'IN_PROGRESS'],[['NEEDS_EVIDENCE'],'NEEDS_EVIDENCE'],[['OVERDUE','NEEDS_EVIDENCE'],'OVERDUE']]) {
    assert.equal(incidentBucket({...allowed,flags}),bucket)
  }
  assert.equal(incidentBucket({...allowed,pending:false,job_status:'DELIVERED'}),'COMPLETED')
  assert.equal(incidentBucket({...allowed,pending:false,job_status:'RETURN_PENDING',flags:['FAILED']}),'IN_PROGRESS')
  assert.equal(incidentBucket({...allowed,pending:false,job_status:'FAILED',flags:['FAILED']}),'PENDING')
  assert.equal(incidentBucket({...allowed,flags:['EXECUTED']}),'IN_PROGRESS')
  assert.equal(new Set(CASE_BUCKETS.map(([key])=>key)).size,CASE_BUCKETS.length)
})
test('Malformed queue data is rejected before rendering while legacy capabilities fail closed', () => {
  const row={parcel_id:4,order_code:'AF-4',pending:true,flags:['PENDING']}
  assert(isIncidentQueue([]));assert(isIncidentQueue([row]));assert.equal(incidentBucket(row),'READ_ONLY')
  for(const value of [null,{},[null],[{...row,parcel_id:0}],[{...row,parcel_id:'4'}],
    [{...row,flags:'PENDING'}],[{...row,pending:null}],[{...row,request_types:['REPORT',null]}]])assert.equal(isIncidentQueue(value),false)
})
test('Queue search combines account-safe projection, accent-insensitive text and exact filters', () => {
  const rows=[{parcel_id:4,order_code:'AF-4',shop:'Đặng Hồng',flags:['OVERDUE'],request_types:['REPORT']},
    {parcel_id:7,shop:'Lan',pending:true,operations:{business_write_allowed:true},flags:['NEEDS_EVIDENCE']}]
  assert.deepEqual(filterIncidentRows(rows,{query:'dang hong'}),[rows[0]])
  assert.deepEqual(filterIncidentRows(rows,{type:'REPORT',bucket:'READ_ONLY'}),[rows[0]])
  assert.deepEqual(filterIncidentRows(rows,{query:'7',bucket:'NEEDS_EVIDENCE'}),[rows[1]])
  assert.deepEqual(filterIncidentRows(rows,{query:'dang',type:'NEEDS_EVIDENCE'}),[])
  assert.deepEqual(filterIncidentRows(null),[])
})
test('Terms notice is account and approved-version scoped, optional storage never grants consent', () => {
  const values=new Map(),storage={getItem:key=>values.get(key),setItem:(key,value)=>values.set(key,value)}
  assert.equal(termsNoticeSeen(2,storage),false)
  markTermsNoticeSeen(2,storage)
  assert.equal(termsNoticeSeen(2,storage),true)
  assert.equal(termsNoticeSeen(3,storage),false)
  assert.deepEqual([...values.keys()],[`flowerai_terms_notice:2:${TERMS_NOTICE_VERSION}`])
  for(const id of [null,0,-1,'2',2.5]){markTermsNoticeSeen(id,storage);assert.equal(termsNoticeSeen(id,storage),true)}
  const broken={getItem(){throw Error('TEST storage unavailable')},setItem(){throw Error('TEST storage unavailable')}}
  assert.equal(termsNoticeSeen(2,broken),false)
  assert.doesNotThrow(()=>markTermsNoticeSeen(2,broken))
  assert.equal(values.size,1)
})
