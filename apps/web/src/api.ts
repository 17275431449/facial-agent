export async function request<T=any>(path:string,init:RequestInit={}):Promise<T>{const r=await fetch('/api'+path,{credentials:'same-origin',...init});const body=await r.json();if(!r.ok)throw new Error(body.error||'请求失败');return body;}
export const json=(body:unknown)=>({headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
