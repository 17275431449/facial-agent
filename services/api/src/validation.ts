import {readFileSync} from 'node:fs';
import {Ajv2020} from 'ajv/dist/2020.js';
import {resolve} from 'node:path';
import {root} from './config.js';
const ajv=new Ajv2020({strict:false});
ajv.addFormat('uuid',/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i);
ajv.addFormat('uri',{type:'string',validate:(value:string)=>{try{return !!new URL(value).protocol;}catch{return false;}}});
const validate=ajv.compile<any>(JSON.parse(readFileSync(resolve(root,'contracts/facial-provider-response.v2.schema.json'),'utf8')));
const validateRequest=ajv.compile<any>(JSON.parse(readFileSync(resolve(root,'contracts/facial-provider-request.v2.schema.json'),'utf8')));
export function validateProviderRequest(value:any){if(!validateRequest(value))throw new Error('分析请求不符合契约');return value;}
export function validateProviderResult(result:any,input:any){
 if(!validate(result))throw new Error('分析响应不符合契约');
 for(const k of ['institution_id','request_id','job_id','execution_id','authorization_id'])if(result[k]!==input[k])throw new Error('分析响应身份不匹配');
 if(result.images.length!==input.photos.length||new Set(result.images.map((i:any)=>i.photo_id)).size!==input.photos.length)throw new Error('分析响应照片数量不匹配');
 for(const item of result.images)if(item.photo_id!==input.photos[item.image_index]?.photo_id)throw new Error('分析响应照片顺序不匹配');
 return result;
}
