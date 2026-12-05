import 'reflect-metadata';
import {Module} from '@nestjs/common';
import {NestFactory} from '@nestjs/core';
import {FastifyAdapter,NestFastifyApplication} from '@nestjs/platform-fastify';
import {randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {resolve,extname,sep} from 'node:path';
import {validateConfig,required,tenant,root} from './config.js';
import {pool,transaction,job,publicJob,encrypt,decrypt} from './db.js';
import {equal,session,newSession,origin,claims,sha} from './auth.js';
import {knowledge} from './knowledge.js';
import {storage} from './storage.js';
import {startWorker} from './worker.js';
@Module({}) class AppModule{}
export async function createApplication(){
validateConfig();
const app=await NestFactory.create<NestFastifyApplication>(AppModule,new FastifyAdapter({bodyLimit:5*1024*1024,logger:false}),{logger:['error','warn']});
const server=app.getHttpAdapter().getInstance();
server.addContentTypeParser(['image/jpeg','image/png'],{parseAs:'buffer'},(_req:any,body:any,done:any)=>done(null,body));
server.addHook('onRequest',async(req:any,reply:any)=>{reply.header('Cache-Control','no-store').header('X-Content-Type-Options','nosniff').header('Referrer-Policy','no-referrer');if(req.url.startsWith('/api/')&&!['/api/login'].includes(req.url)){session(req);if(!['GET','HEAD'].includes(req.method))origin(req);}});
const attempts=new Map<string,{count:number;until:number}>();
server.post('/api/login',{bodyLimit:2048},async(req:any,reply:any)=>{
 origin(req);const key=req.ip;const old=attempts.get(key);const a=old&&old.until>Date.now()?old:{count:0,until:Date.now()+60000};if(a.count>=8)return reply.code(429).send({error:'尝试过于频繁，请一分钟后重试'});
 a.count++;attempts.set(key,a);if(attempts.size>5000)for(const [k,v] of attempts)if(v.until<Date.now())attempts.delete(k);
 if(typeof req.body?.password!=='string'||!equal(req.body.password,required('FACIAL_LOGIN_PASSWORD')))return reply.code(401).send({error:'访问密码不正确'});
 attempts.delete(key);reply.header('Set-Cookie',`facial_session=${newSession()}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800${process.env.FACIAL_COOKIE_SECURE==='true'?'; Secure':''}`).send({ok:true});
});
server.post('/api/logout',async(_req:any,reply:any)=>reply.header('Set-Cookie','facial_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0').send({ok:true}));
server.get('/api/session',async()=>({authenticated:true}));
server.get('/health/live',async()=>({alive:true}));
server.get('/api/status',async()=>{let ready=false,message='';try{const ref=await knowledge();const res=await fetch(new URL('/health/ready',required('FACIAL_PROVIDER_URL')),{signal:AbortSignal.timeout(5000)});ready=res.ok;message=ready?'已就绪，可开始分析':'分析服务尚未就绪';return {ready,message,knowledge_purpose:ref.knowledge_purpose,embedding_model:ref.embedding_model};}catch{return {ready,message:'请先完成数据库、面部知识、模型及图片存储配置'};}});
server.get('/api/jobs',async()=>transaction(async c=>({jobs:(await c.query('SELECT id,status,created_at,error FROM facial_standalone.jobs WHERE tenant_id=$1 ORDER BY created_at DESC LIMIT 50',[tenant()])).rows})));
server.post('/api/jobs',{bodyLimit:8192},async(req:any,reply:any)=>{
 const b=req.body;if(!b||b.consent!==true||typeof b.message!=='string'||b.message.length>2000||!(b.age===null||Number.isInteger(b.age)&&b.age>=0&&b.age<=120))return reply.code(400).send({error:'请确认照片分析授权，并检查年龄与关注描述'});
 await knowledge();const id=randomUUID();await transaction(c=>c.query("INSERT INTO facial_standalone.jobs(id,tenant_id,status,payload) VALUES($1,$2,'uploading',$3)",[id,tenant(),encrypt(id,{message:b.message,age:b.age,consent_at:new Date().toISOString(),images:[],report:''})]));return {id};
});
server.get('/api/jobs/:id',async(req:any)=>{const row=await job(req.params.id);const result=publicJob(row);const photos=await transaction(async c=>(await c.query("SELECT id,photo_id,kind FROM facial_standalone.media WHERE job_id=$1 AND kind='original' ORDER BY created_at,id",[row.id])).rows);return {...result,photos};});
server.post('/api/jobs/:id/photos',async(req:any,reply:any)=>{
 const bytes=req.body;if(!Buffer.isBuffer(bytes)||!bytes.length)return reply.code(400).send({error:'照片不能为空'});
 const check=await fetch(new URL('/internal/v1/validate-image',required('FACIAL_PROVIDER_URL')),{method:'POST',headers:{Authorization:'Bearer '+required('FACIAL_SERVICE_AUTH_SECRET'),'Content-Type':req.headers['content-type']},body:new Uint8Array(bytes),signal:AbortSignal.timeout(30000)});
 if(!check.ok)return reply.code(400).send({error:'照片须为静态JPG或PNG，不超过5MB，短边至少480像素'});
 const id=randomUUID();let ref:any;
 try{return await transaction(async c=>{
  const row=(await c.query('SELECT status FROM facial_standalone.jobs WHERE id=$1 AND tenant_id=$2 FOR UPDATE',[req.params.id,tenant()])).rows[0];
  if(!row||row.status!=='uploading')throw Object.assign(new Error('任务已提交或不存在'),{statusCode:409});
  if(Number((await c.query("SELECT count(*) FROM facial_standalone.media WHERE job_id=$1 AND kind='original'",[req.params.id])).rows[0].count)>=3)throw Object.assign(new Error('最多上传3张照片'),{statusCode:400});
  ref=await storage.put({institutionId:tenant(),scope:'original',id,bytes,mime:req.headers['content-type']});
  await c.query("INSERT INTO facial_standalone.media(id,tenant_id,job_id,photo_id,kind,object_ref) VALUES($1,$2,$3,$1,'original',$4)",[id,tenant(),req.params.id,ref]);return {id};
 });}catch(e){if(ref)await storage.remove(ref,{institutionId:tenant()}).catch(()=>console.error('上传失败后的图片清理未完成'));throw e;}
});
server.post('/api/jobs/:id/submit',async(req:any,reply:any)=>{await knowledge();return transaction(async c=>{
 const row=(await c.query('SELECT status FROM facial_standalone.jobs WHERE id=$1 AND tenant_id=$2 FOR UPDATE',[req.params.id,tenant()])).rows[0];
 if(!row)return reply.code(404).send({error:'任务不存在'});
 if(row.status!=='uploading')return {status:row.status};
 const count=Number((await c.query("SELECT count(*) FROM facial_standalone.media WHERE job_id=$1 AND kind='original'",[req.params.id])).rows[0].count);
 if(count<1||count>3)return reply.code(400).send({error:'请上传1至3张照片'});
 await c.query("UPDATE facial_standalone.jobs SET status='queued',updated_at=now() WHERE id=$1",[req.params.id]);return {status:'queued'};
 });});
server.get('/api/media/:id',async(req:any,reply:any)=>{
 const media=await transaction(async c=>(await c.query('SELECT * FROM facial_standalone.media WHERE id=$1 AND tenant_id=$2',[req.params.id,tenant()])).rows[0]);if(!media)return reply.code(404).send({error:'图片不存在'});
 return reply.type(media.object_ref.mime_type).send(await storage.get(media.object_ref,{institutionId:tenant()}));
});
server.post('/internal/v1/facial-artifacts',async(req:any,reply:any)=>{
 const cap=claims(String(req.headers.authorization||'').replace(/^Bearer /,''),required('FACIAL_ARTIFACT_SECRET'));
 const h=req.headers;const photo=h['x-facial-photo-id'];const kind=h['x-facial-purpose'];
 if(cap.kind!=='artifact'||!cap.photos.includes(photo)||h['x-facial-institution-id']!==tenant()||h['x-facial-job-id']!==cap.job||h['x-facial-execution-id']!==cap.execution||h['x-facial-request-id']!==cap.execution||h['x-facial-authorization-id']!==cap.authorization||!['model-input','result-annotated','result-original'].includes(kind))return reply.code(403).send({error:'图片执行授权无效'});
 const bytes=req.body;if(!Buffer.isBuffer(bytes)||!bytes.length||sha(bytes)!==h['x-content-sha256'])return reply.code(400).send({error:'图片摘要无效'});
 const id=randomUUID();let ref:any;
 try{await transaction(async c=>{
  const row=(await c.query('SELECT status,execution_id,expires_at FROM facial_standalone.jobs WHERE id=$1 AND tenant_id=$2 FOR UPDATE',[cap.job,tenant()])).rows[0];
  if(!row||row.status!=='running'||row.execution_id!==cap.execution||new Date(row.expires_at).getTime()<=Date.now())throw Object.assign(new Error('执行已结束'),{statusCode:403});
  ref=await storage.put({institutionId:tenant(),scope:kind,id,bytes,mime:h['content-type']});
  await c.query('INSERT INTO facial_standalone.media(id,tenant_id,job_id,photo_id,execution_id,kind,object_ref) VALUES($1,$2,$3,$4,$5,$6,$7)',[id,tenant(),cap.job,photo,cap.execution,kind,ref]);
 });}catch(e){if(ref)await storage.remove(ref,{institutionId:tenant()}).catch(()=>console.error('产物图片清理未完成'));throw e;}
 return {image_url:await storage.signedUrl(ref,{institutionId:tenant(),expiresInSeconds:600}),sha256:ref.sha256,mime_type:ref.mime_type,size_bytes:ref.size_bytes};
});
const web=resolve(root,'apps/web/dist');
server.get('/*',async(req:any,reply:any)=>{const path=req.url.split('?')[0];if(path.startsWith('/api/')||path.startsWith('/internal/'))return reply.code(404).send({error:'接口不存在'});const f=resolve(web,'.'+(path==='/'?'/index.html':path));if(!f.startsWith(web+sep))return reply.code(403).send();try{const types:Record<string,string>={'.html':'text/html; charset=utf-8','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};return reply.type(types[extname(f)]||'application/octet-stream').send(await readFile(f));}catch{return reply.code(404).send({error:'页面尚未构建，请先运行 npm run build'});}});
await app.init();
server.setErrorHandler((error:any,_req:any,reply:any)=>{const status=Number(error.statusCode)||500;reply.code(status).send({error:status>=500?'服务暂时不可用，请检查配置或稍后重试':error.message});});
return app;
}
if(process.argv[1]&&resolve(process.argv[1])===import.meta.filename){
const app=await createApplication();
await app.listen(Number(process.env.FACIAL_API_PORT||4280),process.env.FACIAL_API_HOST||'127.0.0.1');
const stop=await startWorker();console.log('面部分析工作台已启动');
let closing=false;async function shutdown(){if(closing)return;closing=true;await stop();await app.close();await pool.end();}
process.on('SIGTERM',()=>void shutdown());process.on('SIGINT',()=>void shutdown());

}
