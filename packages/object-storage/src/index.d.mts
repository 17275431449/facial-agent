export interface ObjectReference {
  provider: 'aliyun_oss';
  bucket: string;
  key: string;
  sha256: string;
  size_bytes: number;
  mime_type: string;
}
export interface ObjectStore {
  put(input: {institutionId:string; scope:string; id:string; bytes:Buffer; mime:string}): Promise<ObjectReference>;
  get(reference:ObjectReference, context:{institutionId:string}): Promise<Buffer>;
  signedUrl(reference:ObjectReference, context:{institutionId:string; expiresInSeconds?:number}): Promise<string>;
  remove(reference:ObjectReference, context:{institutionId:string}): Promise<void>;
}
export function createOssObjectStore(options?: {env?:NodeJS.ProcessEnv; client?:any; signingClient?:any}): ObjectStore;
export function downloadObjectUrl(url:string, options:{allowedHosts:string[]; env?:NodeJS.ProcessEnv; sha256:string; size:number; maxBytes?:number; fetchImpl?:typeof fetch}):Promise<Buffer>;
export function readOssConfiguration(env?:NodeJS.ProcessEnv): {
  bucket:string; region:string; accessKeyId:string; accessKeySecret:string; prefix:string;
  sse:string; kmsKeyId:string; stsToken?:string; endpoint:string; publicEndpoint:string; timeout:number;
};
