import {transaction} from './db.js';
import {required,tenant} from './config.js';
import {createFieldEncryption} from './copied/encryption.mjs';
import {facialRevokedItems} from './copied/governance.mjs';
export async function knowledge(){return transaction(async c=>{
 const binding=(await c.query('SELECT * FROM public.face_analysis_knowledge_bindings WHERE institution_id=$1',[tenant()])).rows[0];
 if(!binding)throw new Error('尚未绑定面部知识索引');
 const index=(await c.query('SELECT * FROM facial_standalone.index_metadata WHERE tenant_id=$1 AND index_id=$2',[tenant(),binding.index_id])).rows[0];
 if(!index||index.status!=='ready'||index.knowledge_domain!=='facial_analysis')throw new Error('面部知识索引未就绪');
 if(binding.knowledge_purpose==='demo'?(process.env.FACIAL_ALLOW_DEMO_KNOWLEDGE!=='true'||index.purpose!=='internal_test'):(binding.knowledge_purpose!=='release'||index.purpose!=='release'||!binding.approval_reference))throw new Error('知识索引用途未获允许');
 const saved=(await c.query('SELECT payload FROM public.knowledge_intake_state WHERE tenant_id=$1',[tenant()])).rows[0];
 const cipher=createFieldEncryption({env:{HUAMEI_FIELD_ENCRYPTION_KEYRING_JSON:required('HUAMEI_FIELD_ENCRYPTION_KEYRING_JSON'),NODE_ENV:'production'}});
 const state=saved?cipher.decryptJson(saved.payload,{tenantId:tenant(),scope:'knowledge.intake',recordId:'state'}):{};
 const scoped=(key:string)=>(state[key]||[]).filter((r:any)=>r.tenant_id===tenant()&&(!r.knowledge_domain||r.knowledge_domain==='facial_analysis'));
 const docs=(await c.query('SELECT * FROM facial_standalone.knowledge_documents WHERE tenant_id=$1 AND build_id=$2',[tenant(),index.build_id])).rows;
 return {knowledge_domain:'facial_analysis',tenant_id:tenant(),index_id:index.index_id,binding_version:Number(binding.revision),knowledge_purpose:binding.knowledge_purpose,manifest_sha256:index.manifest_sha256,embedding_model:index.embedding_model,revoked_item_ids:facialRevokedItems(docs,{deletions:scoped('file_deletions'),rules:scoped('chunk_rules')}).sort(),now:new Date().toISOString()};
});}
export function sameKnowledge(a:any,b:any){return ['index_id','binding_version','knowledge_purpose','manifest_sha256','embedding_model'].every(k=>a[k]===b[k])&&JSON.stringify(a.revoked_item_ids)===JSON.stringify(b.revoked_item_ids);}
