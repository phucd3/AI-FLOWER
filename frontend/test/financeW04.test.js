import assert from 'node:assert/strict'
import test from 'node:test'
import { acknowledgedFinanceW04, canCheck,errorW04,explicitFinanceDecision,integerVnd,isFinanceReviewStop,moneyW04,statusW04 } from '../src/services/financeW04.js'

test('VND distinguishes missing, zero and exact integer strings',()=>{
  assert.equal(moneyW04(null),'Chưa xác định')
  assert.match(moneyW04('0'),/^0\s/)
  assert.match(moneyW04('9007199254740993'),/9\.007\.199\.254\.740\.993/)
  for (const value of ['0','-1','1.1','2e4','9007199254740993','',Infinity]) assert.equal(integerVnd(value),null)
  assert.equal(integerVnd('1700000'),1700000)
})
test('only a second actor can act on a pending case when writes are enabled',()=>{
  const row={status:'PENDING',maker_id:15}
  assert(!canCheck(row,15,true))
  assert(canCheck(row,16,true))
  assert(!canCheck(row,16,false))
  assert(!canCheck({...row,status:'APPLIED'},16,true))
  assert.equal(statusW04('PENDING'),'Chờ xử lý')
  assert.equal(statusW04('UNKNOWN_NEW_STATE'),'Chưa xác định')
  assert(!acknowledgedFinanceW04({}))
  assert(!acknowledgedFinanceW04({id:'test',status:'SENT'}))
  assert(acknowledgedFinanceW04({id:'test',status:'PENDING'}))
})
test('errors preserve retry and uncertain write guidance',()=>{
  assert.match(errorW04({status:429,retryAfterSeconds:8}),/8 giây/)
  assert.match(errorW04({name:'TimeoutError'}),/phản hồi quá lâu/)
  for (const status of [401,403,409,503]) assert.notEqual(errorW04({status}),'Không tải được dữ liệu. Vui lòng thử lại.')
  assert.equal(errorW04(new Error('Chưa xác định kết quả giao dịch.')),'Chưa xác định kết quả giao dịch.')
})
test('closing approval requires a new explicit choice before proposing rejection',()=>{
  assert.equal(explicitFinanceDecision('APPROVE',true),'APPROVE')
  assert.equal(explicitFinanceDecision('APPROVE',false),'')
  assert.equal(explicitFinanceDecision('REJECT',false),'REJECT')
})

test('only explicit REVIEW stops classify a 503 as a known refusal',()=>{
  assert(isFinanceReviewStop({status:503,message:'W084_REVIEW_DECISION_DISABLED'}))
  assert(isFinanceReviewStop({status:503,message:'W084_REVIEW_INTAKE_DISABLED'}))
  assert(!isFinanceReviewStop({status:503,message:'Service unavailable'}))
  assert(!isFinanceReviewStop({status:409,message:'W084_REVIEW_INTAKE_DISABLED'}))
})
