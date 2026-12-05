import {randomUUID} from 'node:crypto';
import {pool,transaction,encrypt,decrypt} from './db.js';
import {knowledge,sameKnowledge} from './knowledge.js';
import {storage} from './storage.js';
import {token,providerToken} from './auth.js';
import {required,tenant} from './config.js';
import {validateProviderResult,validateProviderRequest} from './validation.js';
export async function processOne(){
 const row=await transaction(async c=>{const r=(await c.query("SELECT * FROM facial_standalone.jobs WHERE tenant_id=$1 AND status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1",[tenant()])).rows[0];if(r)await c.query("UPDATE facial_standalone.jobs SET status='running',updated_at=now() WHERE id=$1",[r.id]);return r;});
 if(!row)return false;
 const data=decrypt(row.id,row.payload);const execution=randomUUID();const authorization=randomUUID();
 try{
  const ref=await knowledge();const expires=Math.floor(Date.now()/1000)+600;
  await transaction(c=>c.query('UPDATE facial_standalone.jobs SET execution_id=$2,expires_at=to_timestamp($3) WHERE id=$1',[row.id,execution,expires]));
  const photos=await transaction(async c=>(await c.query("SELECT * FROM facial_standalone.media WHERE job_id=$1 AND kind='original' ORDER BY created_at,id",[row.id])).rows);
  if(!photos.length||photos.length>3)throw new Error('照片数量无效');
  const capability=token({kind:'artifact',job:row.id,execution,authorization,photos:photos.map(p=>p.id),exp:expires},required('FACIAL_ARTIFACT_SECRET'));
  const payload={schema_version:'huamei.facial-provider-request.v2',institution_id:tenant(),request_id:execution,execution_id:execution,job_id:row.id,authorization_id:authorization,expires_at:new Date(expires*1000).toISOString(),artifact_token:capability,knowledge_ref:ref,photos:await Promise.all(photos.map(async p=>({photo_id:p.id,image_url:await storage.signedUrl(p.object_ref,{institutionId:tenant(),expiresInSeconds:600}),sha256:p.object_ref.sha256,mime_type:p.object_ref.mime_type}))),message:data.message,age:data.age,budget:null,focus_areas:[]};
  const body=JSON.stringify(validateProviderRequest(payload));const response=await fetch(required('FACIAL_PROVIDER_URL'),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+providerToken(body,tenant())},body,signal:AbortSignal.timeout(590000),redirect:'error'});
  if(!response.ok)throw new Error('分析服务调用失败');
  const result=validateProviderResult(await response.json(),payload);
  if(!sameKnowledge(ref,await knowledge()))throw new Error('分析期间知识绑定或治理状态发生变化');
  const images:any[]=[];
  for(const item of result.images){
   let mediaId=null;
   if(item.image){const saved=await transaction(async c=>(await c.query("SELECT id FROM facial_standalone.media WHERE job_id=$1 AND photo_id=$2 AND execution_id=$3 AND kind IN ('result-annotated','result-original') AND object_ref->>'sha256'=$4 AND object_ref->>'mime_type'=$5",[row.id,item.photo_id,execution,item.image.sha256,item.image.mime_type])).rows[0]);if(!saved)throw new Error('分析结果图片尚未保存');mediaId=saved.id;}
   const {image,...rest}=item;images.push({...rest,result_media_id:mediaId,result_kind:image?.kind});
  }
  const status=result.partial_success?'partial':([1,6].includes(result.state_code)?'succeeded':'failed');
  await transaction(c=>c.query('UPDATE facial_standalone.jobs SET status=$2,payload=$3,error=$4,updated_at=now(),expires_at=NULL WHERE id=$1',[row.id,status,encrypt(row.id,{...data,report:result.report,images,knowledge:ref,partial_success:result.partial_success}),status==='failed'?result.message:null]));
 }catch{
  await transaction(c=>c.query("UPDATE facial_standalone.jobs SET status='failed',error='本次分析未完成，请检查模型、知识或图片存储配置；不会自动重复调用模型。',updated_at=now(),expires_at=NULL WHERE id=$1",[row.id]));
 }
 return true;
}
export async function startWorker(){
 // 连接级锁保证多个进程只启动一个工作循环；持锁后才处理中断任务。
 const lock=await pool.connect();const acquired=(await lock.query('SELECT pg_try_advisory_lock(738529,4280) AS acquired')).rows[0].acquired;
 if(!acquired){lock.release();throw new Error('独立面部分析工作进程已在运行');}
 await transaction(c=>c.query("UPDATE facial_standalone.jobs SET status='interrupted',error='服务重启中断了分析，请新建任务；未自动重试模型。',updated_at=now(),expires_at=NULL WHERE status='running' AND tenant_id=$1",[tenant()]));
 let stopped=false;let pending:Promise<unknown>=Promise.resolve();
 const timer=setInterval(()=>{if(stopped)return;stopped=true;pending=processOne().catch(()=>console.error('任务队列暂时不可用')).finally(()=>{stopped=false;});},1000);
 return async()=>{clearInterval(timer);await pending;await lock.query('SELECT pg_advisory_unlock(738529,4280)');lock.release();};
}
