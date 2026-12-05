import {isIP} from 'node:net';

const forbidden = () => {
  throw Object.assign(new Error('MEDIA_URL_FORBIDDEN'), {code:'MEDIA_URL_FORBIDDEN', status:503});
};

export function mediaOssScope(env, allowedHosts) {
  const host = env.HUAMEI_MEDIA_OSS_HOST;
  const prefix = env.HUAMEI_MEDIA_OSS_PREFIX;
  if (host === undefined && prefix === undefined) return null;
  if (typeof host !== 'string' || !/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\.oss-[a-z0-9-]+\.aliyuncs\.com$/.test(host) ||
      host.endsWith('-internal.aliyuncs.com') || !allowedHosts.includes(host) ||
      typeof prefix !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9/_-]{0,159}$/.test(prefix) ||
      prefix.endsWith('/') || prefix.includes('//')) forbidden();
  return {host, prefix};
}

export function validateMediaDownloadUrl(value, {allowedHosts = [], env = process.env} = {}) {
  if (typeof value !== 'string' || value.length > 8192 || /[\s\\]/.test(value)) forbidden();
  let url;
  try { url = new URL(value); } catch { forbidden(); }
  if (url.protocol !== 'https:' || url.username || url.password || url.hash || url.port ||
      isIP(url.hostname.replace(/^\[|\]$/g, '')) || url.hostname === 'localhost' ||
      !Array.isArray(allowedHosts) || !allowedHosts.includes(url.hostname)) forbidden();

  const scope = mediaOssScope(env, allowedHosts);
  if (!scope || url.hostname !== scope.host) return url;

  // The URL parser normalizes dot segments. Check the original path, leaving the signature alone.
  const rawPath = /^https:\/\/[^/?#]+(\/[^?#]*)/i.exec(value)?.[1];
  if (!rawPath || !rawPath.startsWith(`/${scope.prefix}/`) ||
      !rawPath.slice(1).split('/').every(segment => segment !== '.' && segment !== '..' &&
        /^[A-Za-z0-9._~-]+$/.test(segment))) forbidden();
  return url;
}
