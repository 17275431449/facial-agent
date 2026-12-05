import assert from 'node:assert/strict';
import {test} from 'node:test';
import {Readable} from 'node:stream';
import OSS from 'ali-oss';
import {createOssObjectStore} from '../src/index.mjs';

const env={HUAMEI_OSS_REGION:'oss-cn-shanghai',HUAMEI_OSS_BUCKET:'media-test',
  HUAMEI_OSS_ENDPOINT:'https://oss-cn-shanghai-internal.aliyuncs.com',
  HUAMEI_OSS_PUBLIC_ENDPOINT:'https://oss-cn-shanghai.aliyuncs.com',
  HUAMEI_OSS_ACCESS_KEY_ID:'synthetic-id',HUAMEI_OSS_ACCESS_KEY_SECRET:'synthetic-secret',HUAMEI_OSS_PREFIX:'test/media'};
function fixture(overrides={}, signingClient) {
  const data=new Map(), calls=[];
  const client={
    async getBucketVersioning(){return {status:200};},
    async put(key,bytes,options){calls.push({key,bytes,options});if(data.has(key))throw {code:'FileAlreadyExists'};data.set(key,Buffer.from(bytes));},
    async getStream(key){const bytes=data.get(key);if(!bytes)throw {code:'NoSuchKey'};return {stream:Readable.from([bytes]),res:{headers:{'content-length':String(bytes.length)}}};},
    async delete(key){data.delete(key);},
    async asyncSignatureUrl(key,options){calls.push({sign:key,options});return `https://media-test.oss-cn-shanghai.aliyuncs.com/${key}?synthetic-signature=1`;},
    ...overrides,
  };
  return {data,calls,store:createOssObjectStore({env,client,signingClient})};
}
const input={institutionId:'hospital-a',scope:'conversation',id:'asset-private-identity',bytes:Buffer.from([0,255,1,2]),mime:'image/png'};

test('an enabled media scope must match the writer bucket and key prefix before any OSS operation',async()=>{
  const host='media-test.oss-cn-shanghai.aliyuncs.com';
  const writer={...env,HUAMEI_MEDIA_ALLOWED_HOSTS:host,HUAMEI_MEDIA_OSS_HOST:host,HUAMEI_MEDIA_OSS_PREFIX:env.HUAMEI_OSS_PREFIX};
  const other='other-bucket.oss-cn-shanghai.aliyuncs.com';
  for (const change of [{HUAMEI_OSS_PREFIX:'huamei/test-v2'},{HUAMEI_MEDIA_ALLOWED_HOSTS:other,HUAMEI_MEDIA_OSS_HOST:other}]) {
    const store=createOssObjectStore({env:{...writer,...change},client:{}});
    await assert.rejects(store.put(input),{code:'OSS_MEDIA_SCOPE_MISMATCH'});
  }
});

test('signed URLs must point to the authorized object even on the right bucket',async()=>{
  const {store}=fixture({async asyncSignatureUrl(){return 'https://media-test.oss-cn-shanghai.aliyuncs.com/other/key?private=1';}});
  const ref=await store.put(input);
  await assert.rejects(store.signedUrl(ref,{institutionId:input.institutionId}),{code:'OSS_SIGNING_FAILED'});
});

test('stores raw bytes privately with SSE, institution-bound immutable names and verified reads',async()=>{
  const {store,calls}=fixture();
  const ref=await store.put(input);
  assert.deepEqual(calls[0].bytes,input.bytes);
  assert.equal(calls[0].options.headers['x-oss-object-acl'],'private');
  assert.equal(calls[0].options.headers['x-oss-server-side-encryption'],'AES256');
  assert.equal(calls[0].options.headers['x-oss-forbid-overwrite'],'true');
  assert.ok(!ref.key.includes(input.id));
  assert.deepEqual(await store.get(ref,{institutionId:'hospital-a'}),input.bytes);
  assert.deepEqual(await store.put(input),ref);
  await assert.rejects(store.get(ref,{institutionId:'hospital-b'}),{code:'OSS_REFERENCE_FORBIDDEN'});
  await assert.rejects(store.get({...ref,bucket:'another-bucket'},{institutionId:'hospital-a'}),{code:'OSS_REFERENCE_FORBIDDEN'});
  await assert.rejects(store.get({...ref,key:ref.key.replace('/conversation/','/../')},{institutionId:'hospital-a'}),{code:'OSS_REFERENCE_FORBIDDEN'});
});
test('never accepts hash mismatch, truncation, or a corrupt idempotent upload',async()=>{
  const {store,data}=fixture();const ref=await store.put(input);
  data.set(ref.key,Buffer.alloc(input.bytes.length));
  await assert.rejects(store.get(ref,{institutionId:'hospital-a'}),{code:'OSS_INTEGRITY_FAILED'});
  await assert.rejects(store.put(input),{code:'OSS_INTEGRITY_FAILED'});
  data.set(ref.key,Buffer.alloc(100));
  await assert.rejects(store.get(ref,{institutionId:'hospital-a'}),{code:'OSS_INTEGRITY_FAILED'});
});
test('signed URLs use the external endpoint, short TTL and do not allow another institution',async()=>{
  const {store,calls}=fixture();const ref=await store.put(input);
  assert.match(await store.signedUrl(ref,{institutionId:'hospital-a'}),/^https:\/\/media-test\.oss-cn-shanghai\.aliyuncs\.com\//);
  assert.equal(calls.at(-1).options.expires,300);
  await assert.rejects(store.signedUrl(ref,{institutionId:'hospital-a',expiresInSeconds:601}),{code:'OSS_URL_TTL_INVALID'});
  await assert.rejects(store.signedUrl(ref,{institutionId:'hospital-b'}),{code:'OSS_REFERENCE_FORBIDDEN'});
  await store.remove(ref,{institutionId:'hospital-a'});
  await assert.rejects(store.get(ref,{institutionId:'hospital-a'}),{code:'OSS_READ_FAILED'});
});
test('real SDK signs private downloads without the response-content-type rejected by OSS',async()=>{
  const signingClient=new OSS({region:env.HUAMEI_OSS_REGION,bucket:env.HUAMEI_OSS_BUCKET,
    endpoint:env.HUAMEI_OSS_PUBLIC_ENDPOINT,secure:true,
    accessKeyId:env.HUAMEI_OSS_ACCESS_KEY_ID,accessKeySecret:env.HUAMEI_OSS_ACCESS_KEY_SECRET});
  const {store,calls}=fixture({},signingClient);
  const ref=await store.put(input);
  const url=new URL(await store.signedUrl(ref,{institutionId:'hospital-a'}));
  assert.equal(url.searchParams.has('response-content-type'),false);
  assert.equal(url.searchParams.get('response-cache-control'),'private, no-store');
  assert.ok(url.searchParams.has('Signature'));
  assert.equal(calls[0].options.headers['Content-Type'],input.mime);
});
test('missing configuration, unencrypted mode, unsafe endpoints and SDK errors fail closed without secrets',async()=>{
  for(const values of [{},{...env,HUAMEI_OSS_SSE:'none'},{...env,HUAMEI_OSS_ENDPOINT:'https://example.com'},
    {...env,HUAMEI_OSS_PUBLIC_ENDPOINT:env.HUAMEI_OSS_ENDPOINT}])
    await assert.rejects(createOssObjectStore({env:values}).put(input));
  const {store}=fixture({put:async()=>{throw new Error('credentials-and-url-must-not-escape');}});
  await assert.rejects(store.put(input),error=>error.message==='OSS_WRITE_FAILED'&&!error.cause);
});
test('versioned or suspended buckets cannot falsely report physical removal or accept new business images',async()=>{
  for(const versionStatus of ['Enabled','Suspended']) {
    const {store}=fixture({getBucketVersioning:async()=>({status:200,versionStatus})});
    await assert.rejects(store.put(input),{code:'OSS_VERSIONING_UNSUPPORTED'});
  }
  let switched=false,removed=false;
  const {store}=fixture({getBucketVersioning:async()=>({status:200,...(switched?{versionStatus:'Enabled'}:{})}),
    delete:async()=>{removed=true;}});
  const ref=await store.put(input);switched=true;
  await assert.rejects(store.remove(ref,{institutionId:'hospital-a'}),{code:'OSS_VERSIONING_UNSUPPORTED'});
  assert.equal(removed,false);
});
