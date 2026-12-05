import pg from 'pg';
import {required,tenant} from './config.js';
import {createFieldEncryption} from './copied/encryption.mjs';
export const pool=new pg.Pool({connectionString:required('FACIAL_DATABASE_URL'),max:8,connectionTimeoutMillis:5000,statement_timeout:15000});
export async function transaction<T>(fn:(c:pg.PoolClient)=>Promise<T>){const c=await pool.connect();try{await c.query('BEGIN');await c.query("SELECT set_config('app.tenant_id',$1,true)",[tenant()]);const result=await fn(c);await c.query('COMMIT');return result;}catch(e){await c.query('ROLLBACK');throw e;}finally{c.release();}}
const cipher=()=>createFieldEncryption({env:{HUAMEI_FIELD_ENCRYPTION_KEYRING_JSON:required('FACIAL_REPORT_KEYRING_JSON'),NODE_ENV:'production'}});
const ctx=(id:string)=>({tenantId:tenant(),scope:'facial.standalone.job',recordId:id});
export const encrypt=(id:string,value:unknown)=>cipher().encryptJson(value,ctx(id));
export const decrypt=(id:string,value:any)=>cipher().decryptJson(value,ctx(id));
export function publicJob(row:any){const data=decrypt(row.id,row.payload);return {id:row.id,status:row.status,created_at:row.created_at,updated_at:row.updated_at,error:row.error,...data};}
export async function job(id:string){return transaction(async c=>{const row=(await c.query('SELECT * FROM facial_standalone.jobs WHERE id=$1 AND tenant_id=$2',[id,tenant()])).rows[0];if(!row)throw Object.assign(new Error('任务不存在'),{statusCode:404});return row;});}
