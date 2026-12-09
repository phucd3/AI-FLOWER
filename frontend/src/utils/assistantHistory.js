// History is selected only by the authenticated account. Guest chats stay in memory.
const PREFIX = 'flowerai_assistant_v2:'
const LEGACY = 'flowerai_ai_history_v1'
const EVENT = 'flowerai-assistant-updated'
export const accountScope = id => typeof id === 'number' && Number.isSafeInteger(id) && id > 0 ? String(id) : null
const keys = id => { const scope = accountScope(id); return scope ? { history:PREFIX+scope, active:PREFIX+scope+':active' } : null }
function read(storage,key,fallback){try{const raw=storage?.getItem(key);return raw?JSON.parse(raw):fallback}catch{return fallback}}
function write(storage,key,value){try{storage?.setItem(key,JSON.stringify(value))}catch{/* Browser storage is optional. */}}
function safe(value,depth=0){
 if(depth>10)return null
 if(typeof value==='string')return /^(?:blob:|data:)/i.test(value)?undefined:value.slice(0,16000)
 if(value==null||typeof value==='number'||typeof value==='boolean')return value
 if(Array.isArray(value))return value.slice(0,40).map(item=>safe(item,depth+1)).filter(item=>item!==undefined)
 if(typeof value==='object')return Object.fromEntries(Object.entries(value).filter(([key])=>!['image','file','vector','local_embedding','preview'].includes(key)).map(([key,item])=>[key,safe(item,depth+1)]).filter(([,item])=>item!==undefined))
 return undefined
}
function entry(value,id){return value&&value.accountId===id&&typeof value.id==='string'&&Array.isArray(value.messages)&&Array.isArray(value.conversation)?safe(value):null}
export function readAssistantHistory(id,storage=globalThis.localStorage){
 const k=keys(id);if(!k)return []
 let result=read(storage,k.history,[]);if(!Array.isArray(result))result=[]
 // Only explicitly scoped legacy threads can be recovered; never assign an
 // unscoped compact thread to whoever logs in next.
 const old=read(storage,LEGACY,[])
 const migrated=Array.isArray(old)?old.map(item=>entry(item,id)).filter(Boolean):[]
 const rows=[...result,...migrated].map(item=>entry(item,id)).filter(Boolean)
 const seen=new Set();return rows.filter(item=>!seen.has(item.id)&&seen.add(item.id)).slice(0,8)
}
export function activeAssistantThread(id,storage=globalThis.localStorage){const k=keys(id);return k?entry(read(storage,k.active,null),id):null}
export function persistAssistantThread(id,item,storage=globalThis.localStorage){
 const k=keys(id);if(!k||!item||(item.accountId!==undefined&&item.accountId!==id))return []
 const clean=entry({...item,accountId:id},id);if(!clean)return []
 const rows=[clean,...readAssistantHistory(id,storage).filter(row=>row.id!==clean.id)].slice(0,8)
 write(storage,k.history,rows);write(storage,k.active,clean)
 if(typeof window!=='undefined')window.dispatchEvent(new CustomEvent(EVENT,{detail:{accountId:id}}))
 return rows
}
export function deleteAssistantThread(id,threadId,storage=globalThis.localStorage){
 const k=keys(id);if(!k)return []
 const rows=readAssistantHistory(id,storage).filter(item=>item.id!==threadId);write(storage,k.history,rows)
 if(activeAssistantThread(id,storage)?.id===threadId)try{storage?.removeItem(k.active)}catch{/* Optional storage. */}
 // Prevent a deleted scoped legacy thread from being reimported.
 const legacy=read(storage,LEGACY,[])
 if(Array.isArray(legacy))write(storage,LEGACY,legacy.filter(item=>!(item?.accountId===id&&item?.id===threadId)))
 return rows
}
export function clearActiveAssistantThread(id,storage=globalThis.localStorage){const k=keys(id);if(k)try{storage?.removeItem(k.active)}catch{/* Optional storage. */}}
export function floatingAssistantAllowed(path,role){
 return (!role||role==='CUSTOMER')&&(/^\/(?:search|sellers)?\/?$/.test(path)||/^\/(?:product|shop)\/[1-9][0-9]*\/?$/.test(path))
}
