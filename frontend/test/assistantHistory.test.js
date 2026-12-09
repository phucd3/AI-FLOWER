import test from 'node:test'
import assert from 'node:assert/strict'
import {readAssistantHistory,activeAssistantThread,persistAssistantThread,deleteAssistantThread,floatingAssistantAllowed} from '../src/utils/assistantHistory.js'
const memory=()=>{const values=new Map();return {getItem:key=>values.get(key)||null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)}}
const thread=(id,text)=>({id,title:text,messages:[{role:'user',text,image:'blob:private'}],conversation:[{role:'user',content:text}],updatedAt:'2026-12-09'})
test('floating and page share only the active authenticated account; guests do not inherit',()=>{
 const storage=memory();persistAssistantThread(1,thread('a','account one'),storage)
 assert.equal(activeAssistantThread(1,storage).id,'a');assert.deepEqual(readAssistantHistory(2,storage),[])
 persistAssistantThread(2,thread('b','account two'),storage)
 assert.equal(activeAssistantThread(1,storage).title,'account one');assert.equal(activeAssistantThread(2,storage).title,'account two')
 assert.equal(activeAssistantThread(undefined,storage),null);assert.deepEqual(persistAssistantThread(undefined,thread('g','guest'),storage),[])
 assert.deepEqual(persistAssistantThread(2,{...thread('bad','private'),accountId:1},storage),[])
 assert.equal(activeAssistantThread(1,storage).messages[0].image,undefined)
 deleteAssistantThread(1,'a',storage);assert.equal(activeAssistantThread(1,storage),null)
 assert.equal(activeAssistantThread(2,storage).id,'b')
})
test('unscoped legacy compact history is never assigned to another account',()=>{
 const storage=memory();storage.setItem('flowerai_ai_history_v1',JSON.stringify([thread('unsafe','unknown owner'),{...thread('safe','mine'),accountId:1}]))
 assert.deepEqual(readAssistantHistory(2,storage),[]);assert.deepEqual(readAssistantHistory(1,storage).map(x=>x.id),['safe'])
 deleteAssistantThread(1,'safe',storage);assert.deepEqual(readAssistantHistory(1,storage),[])
})
test('floating assistant only appears on shopping routes and never on financial or backoffice routes',()=>{
 for(const path of ['/','/search','/product/7','/shop/2','/sellers'])assert(floatingAssistantAllowed(path,'CUSTOMER'))
 for(const path of ['/ai','/cart','/checkout','/wallet','/orders/1','/admin','/seller','/driver','/login'])assert.equal(floatingAssistantAllowed(path,'CUSTOMER'),false)
 assert.equal(floatingAssistantAllowed('/','SELLER'),false);assert(floatingAssistantAllowed('/',undefined))
})
