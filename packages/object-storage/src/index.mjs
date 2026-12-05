import OSS from 'ali-oss';
import {createHash} from 'node:crypto';
import {mediaOssScope, validateMediaDownloadUrl} from './media-url.mjs';

const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const fail = code => { throw Object.assign(new Error(code), {code, status:503}); };
const institutionPattern = /^[a-z0-9][a-z0-9_-]{1,63}$/;
const scopePattern = /^[a-z][a-z0-9-]{1,47}$/;
const maxBytes = 64 * 1024 * 1024;

export async function downloadObjectUrl(value, {allowedHosts=[], env=process.env, sha256, size, maxBytes:limit=maxBytes, fetchImpl=fetch}={}) {
  const url = validateMediaDownloadUrl(value, {allowedHosts, env});
  if (typeof sha256!=='string' || !/^[a-f0-9]{64}$/.test(sha256) ||
      !Number.isSafeInteger(limit) || limit<1 || limit>maxBytes ||
      !Number.isSafeInteger(size) || size<1 || size>limit)
    fail('MEDIA_METADATA_INVALID');
  let response;
  try {
    response=await fetchImpl(url,{redirect:'error',signal:AbortSignal.timeout(15000)});
    if (!response.ok || response.redirected || !response.body) fail('MEDIA_DOWNLOAD_FAILED');
    const length=response.headers.get('content-length');
    if (length!==null && (!/^\d+$/.test(length) || Number(length)!==size)) fail('MEDIA_INTEGRITY_FAILED');
    const parts=[]; let received=0;
    for await (const part of response.body) {
      received+=part.length;
      if(received>size) fail('MEDIA_INTEGRITY_FAILED');
      parts.push(part);
    }
    const bytes=Buffer.concat(parts,received);
    if(received!==size || digest(bytes)!==sha256) fail('MEDIA_INTEGRITY_FAILED');
    return bytes;
  } catch (error) {
    // Transport and cleanup failures may contain the private signed URL.
    try { await response?.body?.cancel(); } catch {}
    fail(error?.code==='MEDIA_INTEGRITY_FAILED'?error.code:'MEDIA_DOWNLOAD_FAILED');
  }
}

function endpoint(value, bucket, external = false) {
  let url;
  try { url = new URL(value); } catch { fail('OSS_ENDPOINT_INVALID'); }
  if (url.protocol !== 'https:' || url.username || url.password || url.port ||
      url.pathname !== '/' || url.search || url.hash) fail('OSS_ENDPOINT_INVALID');
  // Restrict signing and transport to actual OSS endpoints, not arbitrary hosts.
  const host = url.hostname.startsWith(`${bucket}.`) ? url.hostname.slice(bucket.length + 1) : url.hostname;
  if (!/^oss-[a-z0-9-]+\.aliyuncs\.com$/.test(host) || external && host.includes('-internal.'))
    fail('OSS_ENDPOINT_INVALID');
  return `https://${host}`;
}

export function readOssConfiguration(env = process.env) {
  const bucket = String(env.HUAMEI_OSS_BUCKET || '').trim();
  const region = String(env.HUAMEI_OSS_REGION || '').trim();
  const accessKeyId = String(env.HUAMEI_OSS_ACCESS_KEY_ID || '').trim();
  const accessKeySecret = String(env.HUAMEI_OSS_ACCESS_KEY_SECRET || '').trim();
  const prefix = String(env.HUAMEI_OSS_PREFIX || '').replace(/^\/+|\/+$/g, '');
  if (!/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(bucket) || !/^oss-[a-z0-9-]+$/.test(region) ||
      !accessKeyId || !accessKeySecret || !prefix) fail('OSS_CONFIGURATION_REQUIRED');
  if (!/^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,159}$/.test(prefix) || prefix.includes('//')) fail('OSS_PREFIX_INVALID');
  const sse = String(env.HUAMEI_OSS_SSE || 'AES256');
  const kmsKeyId = String(env.HUAMEI_OSS_SSE_KMS_KEY_ID || '');
  if (!['AES256', 'KMS'].includes(sse) || sse === 'KMS' && !kmsKeyId) fail('OSS_ENCRYPTION_REQUIRED');
  const transportEndpoint = endpoint(env.HUAMEI_OSS_ENDPOINT, bucket);
  const publicEndpoint = endpoint(env.HUAMEI_OSS_PUBLIC_ENDPOINT, bucket, true);
  // Writers and URL consumers must agree on the same bucket and environment prefix.
  const allowedHosts = String(env.HUAMEI_MEDIA_ALLOWED_HOSTS || '').split(',').map(host => host.trim());
  const scope = mediaOssScope(env, allowedHosts);
  if (scope && (scope.host !== `${bucket}.${new URL(publicEndpoint).hostname}` || scope.prefix !== prefix))
    fail('OSS_MEDIA_SCOPE_MISMATCH');
  const timeout = Number(env.HUAMEI_OSS_TIMEOUT_MS || 30000);
  if (!Number.isInteger(timeout) || timeout < 1000 || timeout > 120000) fail('OSS_TIMEOUT_INVALID');
  return {bucket, region, accessKeyId, accessKeySecret, prefix, sse, kmsKeyId,
    stsToken:env.HUAMEI_OSS_STS_TOKEN || undefined, endpoint:transportEndpoint, publicEndpoint, timeout};
}

export function createOssObjectStore({env = process.env, client, signingClient} = {}) {
  // Lazy configuration keeps unrelated services from needing media credentials.
  let configured, transport, signer;
  const config = () => configured ||= readOssConfiguration(env);
  const clients = () => {
    const value = config();
    const options = {region:value.region, bucket:value.bucket, accessKeyId:value.accessKeyId,
      accessKeySecret:value.accessKeySecret, stsToken:value.stsToken, secure:true, timeout:value.timeout};
    transport ||= client || new OSS({...options, endpoint:value.endpoint});
    signer ||= signingClient || client || new OSS({...options, endpoint:value.publicEndpoint});
    return {transport, signer};
  };
  const authorize = (ref, institutionId) => {
    const value = config();
    if (!institutionPattern.test(institutionId || '') || !ref || ref.provider !== 'aliyun_oss' ||
        ref.bucket !== value.bucket || typeof ref.key !== 'string' ||
        !ref.key.startsWith(`${value.prefix}/${institutionId}/`) ||
        !/^[a-f0-9]{64}$/.test(ref.sha256 || '') || !Number.isSafeInteger(ref.size_bytes) ||
        ref.size_bytes < 1 || ref.size_bytes > maxBytes || typeof ref.mime_type !== 'string' ||
        !/^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(ref.mime_type)) fail('OSS_REFERENCE_FORBIDDEN');
    const suffix = ref.key.slice(`${value.prefix}/${institutionId}/`.length);
    if (!/^[a-z][a-z0-9-]{1,47}\/[a-f0-9]{64}\/[a-f0-9]{64}$/.test(suffix) ||
        !suffix.endsWith(`/${ref.sha256}`)) fail('OSS_REFERENCE_FORBIDDEN');
    return value;
  };
  const requireUnversionedBucket = async () => {
    try {
      const value = await clients().transport.getBucketVersioning(config().bucket);
      if (value.versionStatus) fail('OSS_VERSIONING_UNSUPPORTED');
    } catch (error) {
      fail(error?.code === 'OSS_VERSIONING_UNSUPPORTED' ? error.code : 'OSS_BUCKET_POLICY_UNVERIFIED');
    }
  };
  const get = async (ref, {institutionId} = {}) => {
    authorize(ref, institutionId);
    const {transport} = clients();
    let stream;
    try {
      const result = await transport.getStream(ref.key);
      stream = result.stream;
      const declared = Number(result.res?.headers?.['content-length']);
      if (Number.isFinite(declared) && declared !== ref.size_bytes) fail('OSS_INTEGRITY_FAILED');
      const chunks = []; let length = 0;
      for await (const chunk of stream) {
        length += chunk.length;
        if (length > ref.size_bytes) fail('OSS_INTEGRITY_FAILED');
        chunks.push(chunk);
      }
      const bytes = Buffer.concat(chunks, length);
      if (length !== ref.size_bytes || digest(bytes) !== ref.sha256) fail('OSS_INTEGRITY_FAILED');
      return bytes;
    } catch (error) {
      stream?.destroy?.();
      fail(error?.code === 'OSS_INTEGRITY_FAILED' ? error.code : 'OSS_READ_FAILED');
    }
  };
  return {
    async put({institutionId, scope, id, bytes, mime}) {
      const value = config();
      if (!institutionPattern.test(institutionId || '') || !scopePattern.test(scope || '') ||
          typeof id !== 'string' || !id || id.length > 1024 || !Buffer.isBuffer(bytes) ||
          !bytes.length || bytes.length > maxBytes || !/^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(mime || ''))
        fail('OSS_OBJECT_INVALID');
      const sha256 = digest(bytes);
      const ref = {provider:'aliyun_oss', bucket:value.bucket,
        key:`${value.prefix}/${institutionId}/${scope}/${digest(id)}/${sha256}`,
        sha256, size_bytes:bytes.length, mime_type:mime};
      const {transport} = clients();
      await requireUnversionedBucket();
      try {
        await transport.put(ref.key, bytes, {headers:{'Content-Type':mime,
          'Cache-Control':'private, no-store', 'x-oss-object-acl':'private',
          'x-oss-forbid-overwrite':'true', 'x-oss-server-side-encryption':value.sse,
          ...(value.sse === 'KMS' ? {'x-oss-server-side-encryption-key-id':value.kmsKeyId} : {}),
          'x-oss-meta-sha256':sha256}});
      } catch (error) {
        if (error?.code !== 'FileAlreadyExists') fail('OSS_WRITE_FAILED');
        // A retry may encounter its immutable object. Never silently accept different bytes.
        await get(ref, {institutionId});
      }
      return ref;
    },
    get,
    async signedUrl(ref, {institutionId, expiresInSeconds = 300} = {}) {
      const value = authorize(ref, institutionId);
      if (!Number.isInteger(expiresInSeconds) || expiresInSeconds < 1 || expiresInSeconds > 600)
        fail('OSS_URL_TTL_INVALID');
      try {
        const {signer} = clients();
        // OSS rejects response-content-type overrides (0017-00000902); use upload metadata.
        const url = await signer.asyncSignatureUrl(ref.key, {expires:expiresInSeconds,
          response:{'cache-control':'private, no-store'}});
        const parsed = new URL(url);
        if (parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.port || parsed.hash ||
            parsed.hostname !== `${value.bucket}.${new URL(value.publicEndpoint).hostname}` || parsed.pathname !== `/${ref.key}`)
          fail('OSS_SIGNING_FAILED');
        return url;
      } catch { fail('OSS_SIGNING_FAILED'); }
    },
    async remove(ref, {institutionId} = {}) {
      authorize(ref, institutionId);
      await requireUnversionedBucket();
      try { await clients().transport.delete(ref.key); }
      catch (error) { if (error?.code !== 'NoSuchKey') fail('OSS_DELETE_FAILED'); }
    },
  };
}
