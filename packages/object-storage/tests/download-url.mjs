import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createHash} from 'node:crypto';
import {downloadObjectUrl} from '@huamei/backend-object-storage';

const host='media.example.invalid';
const signedUrl=`https://${host}/private/photo?signature=must-stay-private`;
const bytes=Buffer.from([0,255,17,40,90]);
const metadata={allowedHosts:[host],sha256:createHash('sha256').update(bytes).digest('hex'),size:bytes.length};
const safeFailure=code=>error=>error.code===code&&error.message===code&&error.status===503&&!error.cause
  &&!JSON.stringify(error).includes('must-stay-private');

test('downloads an exact HTTPS host as bounded raw bytes using the public package export',async()=>{
  let calls=0;
  const actual=await downloadObjectUrl(signedUrl,{...metadata,maxBytes:bytes.length,
    fetchImpl:async(url,options)=>{
      calls++;
      assert.equal(url.href,signedUrl);
      assert.equal(options.redirect,'error');
      assert.ok(options.signal instanceof AbortSignal);
      assert.equal(options.signal.aborted,false);
      return new Response(bytes,{headers:{'content-length':String(bytes.length)}});
    }});
  assert.equal(calls,1);
  assert.deepEqual(actual,bytes);
  assert.ok(Buffer.isBuffer(actual));
});

test('rejects unapproved, credentialed, non-HTTPS, IP and ambiguous URLs before network I/O',async()=>{
  let calls=0;
  const options={...metadata,fetchImpl:async()=>{calls++;return new Response(bytes);}};
  for(const value of [null,{},'not-a-url',`http://${host}/a`,`ftp://${host}/a`,
    `https://${host}.evil.invalid/a`,`https://sub.${host}/a`,`https://user:secret@${host}/a`,
    `https://${host}/a#fragment`,`https://${host}:444/a`,`https://${host}/a b`,`https://${host}\\evil/a`,
    `https://${host}/${'a'.repeat(8192)}`])
    await assert.rejects(downloadObjectUrl(value,options),safeFailure('MEDIA_URL_FORBIDDEN'));
  // Even an accidentally permissive deployment list must not enable literal IPs.
  for(const ip of ['127.0.0.1','2130706433','[::1]','[2001:db8::1]','localhost'])
    await assert.rejects(downloadObjectUrl(`https://${ip}/a`,{...options,allowedHosts:[ip]}),safeFailure('MEDIA_URL_FORBIDDEN'));
  for(const allowedHosts of [[],`${host}.evil.invalid`,null])
    await assert.rejects(downloadObjectUrl(signedUrl,{...options,allowedHosts}),safeFailure('MEDIA_URL_FORBIDDEN'));
  assert.equal(calls,0);
});

test('rejects redirects even when their destination is also approved',async()=>{
  for(const status of [301,302,303,307,308])
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
      fetchImpl:async()=>new Response(null,{status,headers:{location:`https://${host}/other`}})}),safeFailure('MEDIA_DOWNLOAD_FAILED'));
  const response=new Response(bytes);
  Object.defineProperty(response,'redirected',{value:true});
  await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,fetchImpl:async()=>response}),safeFailure('MEDIA_DOWNLOAD_FAILED'));
});

test('limits signed URLs on the shared bucket to literal object keys under the configured prefix',async()=>{
  const bucketHost='media-test.oss-cn-shanghai.aliyuncs.com';
  const prefix='huamei/dev-test-v1';
  const allowedHosts=[bucketHost,host];
  const env={HUAMEI_MEDIA_OSS_HOST:bucketHost,HUAMEI_MEDIA_OSS_PREFIX:prefix};
  const options={...metadata,allowedHosts,env,fetchImpl:async()=>new Response(bytes)};
  const signed=path=>`https://${bucketHost}${path}?signature=must-stay-private%2F%3D`;
  assert.deepEqual(await downloadObjectUrl(signed(`/${prefix}/team/photo-1.png`),options),bytes);
  assert.deepEqual(await downloadObjectUrl(signedUrl,options),bytes,'other approved providers keep their path policy');
  let calls=0;
  const guarded={...options,fetchImpl:async()=>{calls++;return new Response(bytes);}};
  for(const path of [`/${prefix}`,`/${prefix}/`,`/${prefix}-other/key`,'/huamei/test-v2/team/photo',
    `/${prefix}/key//part`,`/${prefix}/key/./part`,`/${prefix}/key/../part`,
    `/${prefix}/%2e%2e/other`,`/${prefix}/key%2fpart`,`/${prefix}/key%252fpart`])
    await assert.rejects(downloadObjectUrl(signed(path),guarded),safeFailure('MEDIA_URL_FORBIDDEN'));
  for(const invalid of [{HUAMEI_MEDIA_OSS_PREFIX:prefix},{HUAMEI_MEDIA_OSS_HOST:bucketHost},
    {HUAMEI_MEDIA_OSS_HOST:'',HUAMEI_MEDIA_OSS_PREFIX:''},{...env,HUAMEI_MEDIA_OSS_PREFIX:'a//b'},
    {...env,HUAMEI_MEDIA_OSS_PREFIX:'/a'},{...env,HUAMEI_MEDIA_OSS_HOST:'invalid.example'},
    {...env,HUAMEI_MEDIA_OSS_HOST:'media-test.oss-cn-shanghai-internal.aliyuncs.com'}])
    await assert.rejects(downloadObjectUrl(signedUrl,{...guarded,env:invalid}),safeFailure('MEDIA_URL_FORBIDDEN'));
  await assert.rejects(downloadObjectUrl(signedUrl,{...guarded,allowedHosts:[host]}),safeFailure('MEDIA_URL_FORBIDDEN'));
  assert.equal(calls,0);
});

test('requires bounded integer metadata and a SHA-256 digest before any download',async()=>{
  let calls=0;
  const fetchImpl=async()=>{calls++;return new Response(bytes);};
  for(const invalid of [{sha256:null},{sha256:metadata.sha256.toUpperCase()},{sha256:'f'.repeat(63)},
    ...[0,-1,NaN,Infinity,1.5,'5',64*1024*1024+1].map(size=>({size})),
    ...[0,-1,NaN,Infinity,1.5,'5',64*1024*1024+1,bytes.length-1].map(maxBytes=>({maxBytes}))])
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,fetchImpl,...invalid}),safeFailure('MEDIA_METADATA_INVALID'));
  assert.equal(calls,0);
});

test('checks declared length, streamed length and digest independently',async()=>{
  for(const length of ['invalid','0',String(bytes.length-1),String(bytes.length+1)])
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
      fetchImpl:async()=>new Response(bytes,{headers:{'content-length':length}})}),safeFailure('MEDIA_INTEGRITY_FAILED'));
  for(const body of [bytes.subarray(1),Buffer.concat([bytes,Buffer.of(1)]),Buffer.alloc(bytes.length),Buffer.alloc(0)])
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,fetchImpl:async()=>new Response(body)}),safeFailure('MEDIA_INTEGRITY_FAILED'));
  assert.deepEqual(await downloadObjectUrl(signedUrl,{...metadata,fetchImpl:async()=>new Response(bytes)}),bytes,
    'a response without content-length is still verified from its bounded bytes');
});

test('stops an oversized stream immediately and closes its reader',async()=>{
  let yielded=0,closed=false;
  const body={async *[Symbol.asyncIterator](){
    try {yielded++;yield bytes;yielded++;yield Buffer.of(1);yielded++;yield Buffer.alloc(1024);}
    finally {closed=true;}
  },async cancel(){}};
  await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
    fetchImpl:async()=>({ok:true,redirected:false,headers:new Headers(),body})}),safeFailure('MEDIA_INTEGRITY_FAILED'));
  assert.equal(yielded,2);
  assert.equal(closed,true);
});

test('fetch, stream and synchronous or asynchronous cleanup errors never expose signed URLs',async()=>{
  await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
    fetchImpl:async()=>{throw new Error(signedUrl);}}),safeFailure('MEDIA_DOWNLOAD_FAILED'));
  for(const cancel of [()=>{throw new Error(signedUrl);},async()=>{throw new Error(signedUrl);}]){
    const body={async *[Symbol.asyncIterator](){yield bytes.subarray(0,1);throw new Error(signedUrl);},cancel};
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
      fetchImpl:async()=>({ok:true,redirected:false,headers:new Headers(),body})}),safeFailure('MEDIA_DOWNLOAD_FAILED'));
    await assert.rejects(downloadObjectUrl(signedUrl,{...metadata,
      fetchImpl:async()=>({ok:false,redirected:false,headers:new Headers(),body})}),safeFailure('MEDIA_DOWNLOAD_FAILED'));
  }
});
