import {mkdirSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {root,config,environments,missing,serialize} from './env.mjs';
const values=config();const absent=missing(values);if(absent.length)throw new Error('配置缺失：'+absent.join(', '));
for(const key of ['FACIAL_DATABASE_URL','FACIAL_READER_DATABASE_URL']){const url=new URL(values[key]);if(['127.0.0.1','localhost'].includes(url.hostname))url.hostname='host.docker.internal';values[key]=url.href;}
mkdirSync(resolve(root,'.runtime'),{recursive:true,mode:0o700});
for(const [name,env] of Object.entries(environments(values)))writeFileSync(resolve(root,'.runtime',name+'.env'),serialize(env),{mode:0o600});
console.log('已生成分服务配置，未输出密钥。');
