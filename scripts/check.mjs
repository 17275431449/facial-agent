import {config,missing} from './env.mjs';
try{const absent=missing(config());if(absent.length){console.error('请在 .env 填写以下配置项：\n'+absent.join('\n'));process.exitCode=1;}else console.log('配置项齐全。运行服务后仍需验证数据库、OSS、模型及面部索引连通性。');}catch(e){console.error(e.message);process.exitCode=1;}
