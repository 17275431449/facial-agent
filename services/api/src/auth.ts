import {createHash,createHmac,randomUUID,timingSafeEqual} from 'node:crypto';
import type {FastifyRequest} from 'fastify';
import {required} from './config.js';
export const sha=(v:Buffer|string)=>createHash('sha256').update(v).digest('hex');
export function equal(a:string,b:string){return timingSafeEqual(Buffer.from(sha(a),'hex'),Buffer.from(sha(b),'hex'));}
export function token(payload:Record<string,unknown>,secret:string){const p=Buffer.from(JSON.stringify(payload)).toString('base64url');return `${p}.${createHmac('sha256',secret).update(p).digest('base64url')}`;}
export function claims(value:string,secret:string){try{const [p,s,...extra]=value.split('.');if(extra.length||!p||!s||!equal(s,createHmac('sha256',secret).update(p).digest('base64url')))throw 0;const c=JSON.parse(Buffer.from(p,'base64url').toString());if(typeof c.exp!=='number'||c.exp<=Date.now()/1000)throw 0;return c;}catch{throw Object.assign(new Error('凭据无效或已过期'),{statusCode:401});}}
export function session(req:FastifyRequest){const raw=(req.headers.cookie||'').split(';').map(x=>x.trim()).find(x=>x.startsWith('facial_session='));const c=claims(raw?.slice(15)||'',required('FACIAL_SESSION_SECRET'));if(c.kind!=='session')throw Object.assign(new Error('请先登录'),{statusCode:401});return c;}
export function newSession(){return token({kind:'session',id:randomUUID(),exp:Math.floor(Date.now()/1000)+28800},required('FACIAL_SESSION_SECRET'));}
export function origin(req:FastifyRequest){const allowed=required('FACIAL_ALLOWED_ORIGINS').split(',');if(!req.headers.origin||!allowed.includes(req.headers.origin))throw Object.assign(new Error('请求来源无效'),{statusCode:403});}
export function providerToken(body:string,institutionId:string){const enc=(v:unknown)=>Buffer.from(JSON.stringify(v)).toString('base64url');const now=Math.floor(Date.now()/1000);const h=enc({alg:'HS256',typ:'HMAC-JWT'});const p=enc({sub:'facial-standalone',aud:'huamei.facial-provider',tenant_id:institutionId,authorization_context_hash:sha(body),iat:now,exp:now+60});const v=`${h}.${p}`;return v+'.'+createHmac('sha256',required('FACIAL_SERVICE_AUTH_SECRET')).update(v).digest('base64url');}
