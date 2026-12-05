import {resolve} from 'node:path';
export const root=resolve(import.meta.dirname,'../../..');
export const required=(key:string):string=>{const value=process.env[key]?.trim();if(!value)throw new Error(`CONFIG_REQUIRED_${key}`);return value;};
export const tenant=()=>required('FACIAL_TENANT_ID');
export function validateConfig(){
 for(const k of ['FACIAL_DATABASE_URL','FACIAL_TENANT_ID','FACIAL_LOGIN_PASSWORD','FACIAL_REPORT_KEYRING_JSON','HUAMEI_FIELD_ENCRYPTION_KEYRING_JSON','FACIAL_PROVIDER_URL']) required(k);
 for(const k of ['FACIAL_SESSION_SECRET','FACIAL_SERVICE_AUTH_SECRET','FACIAL_ARTIFACT_SECRET']) if(required(k).length<32)throw new Error(`CONFIG_SECRET_INVALID_${k}`);
 if(new Set(['FACIAL_SESSION_SECRET','FACIAL_SERVICE_AUTH_SECRET','FACIAL_ARTIFACT_SECRET'].map(required)).size!==3)throw new Error('CONFIG_SECRETS_MUST_DIFFER');
 if(required('FACIAL_LOGIN_PASSWORD').length<12)throw new Error('CONFIG_PASSWORD_TOO_SHORT');
 if(!/^[a-z0-9][a-z0-9_-]{2,63}$/.test(tenant()))throw new Error('CONFIG_TENANT_INVALID');
}
