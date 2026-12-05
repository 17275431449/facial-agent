export function mediaOssScope(env:NodeJS.ProcessEnv, allowedHosts:string[]):{host:string; prefix:string} | null;
export function validateMediaDownloadUrl(value:string, options?:{allowedHosts?:string[]; env?:NodeJS.ProcessEnv}):URL;
