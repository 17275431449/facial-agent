import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {resolve} from 'node:path';
import {root,config,environments,missing} from './env.mjs';
const values=config();const absent=missing(values);if(absent.length)throw new Error('配置不完整，请运行 npm run check：'+absent.join(', '));
const python=resolve(root,'services/analyzer/.venv/bin/python');const entry=resolve(root,'services/api/dist/main.js');
if(!existsSync(python)||!existsSync(entry)||!existsSync(resolve(root,'apps/web/dist/index.html')))throw new Error('请先安装 Python 依赖并运行 npm run build');
const envs=environments(values);const system=Object.fromEntries(['PATH','HOME','TMPDIR','LANG','SSL_CERT_FILE','SSL_CERT_DIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
const children=[];let stopping=false;
function stop(){if(stopping)return;stopping=true;for(const child of children)child.kill('SIGTERM');}
for(const [cmd,args,cwd,env] of [[python,['-m','facial_agent.api','--host',values.FACIAL_ANALYZER_HOST||'127.0.0.1','--port',values.FACIAL_ANALYZER_PORT||'8767','--env-file','/dev/null'],resolve(root,'services/analyzer'),envs.python],[process.execPath,[entry],root,envs.node]]){
 const child=spawn(cmd,args,{cwd,env:{...system,...env,PYTHONDONTWRITEBYTECODE:'1',PYTHONUNBUFFERED:'1'},stdio:'inherit'});children.push(child);child.on('error',()=>{console.error('子进程启动失败');stop();process.exitCode=1;});child.on('exit',code=>{if(!stopping){process.exitCode=code||1;stop();}});
}
process.on('SIGINT',stop);process.on('SIGTERM',stop);
console.log(`工作台：http://127.0.0.1:${values.FACIAL_API_PORT||4280}/`);
