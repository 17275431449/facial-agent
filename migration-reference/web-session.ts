// Same IAM protocol as the other staff consoles; credentials never enter UI state.
// The refresh credential stays in the server's HttpOnly cookie.
export class SessionError extends Error {
  readonly status = 401;
}
interface IdentityToken {
  access_token?: string;
  sub?: string;
  realm?: string;
  saas_tenant_id?: string;
  institution_id?: string;
}
export function createStaffSession(transport: typeof fetch = (...args) => fetch(...args)) {
  let token: string | undefined;
  let scope: string | undefined;
  let generation = 0;
  let refreshing: Promise<void> | undefined;
  const scopeOf = (identity: IdentityToken) => JSON.stringify([identity.sub, identity.realm, identity.saas_tenant_id, identity.institution_id]);
  const clear = () => { generation += 1; token = undefined; scope = undefined; refreshing = undefined; };
  async function request(path: string, init: RequestInit, bearer?: string) {
    if (!path.startsWith('/api/') || path.includes('\\')) throw new Error('无效的 API 地址');
    const headers = new Headers(init.headers); headers.delete('Authorization');
    if (bearer) headers.set('Authorization', `Bearer ${bearer}`);
    return transport(path, { ...init, headers, credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
  }
  async function refresh() {
    if (!refreshing) {
      const version = generation; const expectedScope = scope;
      const work = request('/api/auth/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', signal: AbortSignal.timeout(10000) })
        .then(async response => {
          if (!response.ok) throw new SessionError('员工登录已过期，请重新登录。');
          const identity = await response.json() as IdentityToken;
          if (version !== generation || !identity.access_token || !identity.sub || !identity.institution_id) throw new SessionError('员工身份已变化，请重新登录。');
          if (expectedScope !== undefined && scopeOf(identity) !== expectedScope) throw new SessionError('员工或机构已变化，请重新打开工作台。');
          token = identity.access_token; scope = scopeOf(identity);
        }).catch(error => { if (version === generation) token = undefined; throw error; });
      refreshing = work;
      void work.finally(() => { if (refreshing === work) refreshing = undefined; }).catch(() => {});
    }
    return refreshing;
  }
  async function authenticatedFetch(path: string, init: RequestInit = {}) {
    const version = generation;
    if (!token) await refresh();
    if (version !== generation) throw new SessionError('员工身份已变化。');
    const previous = token;
    let response = await request(path, init, previous);
    if (version !== generation) throw new SessionError('员工身份已变化。');
    if (response.status === 401) {
      await response.body?.cancel();
      if (token === previous) await refresh();
      if (version !== generation) throw new SessionError('员工身份已变化。');
      response = await request(path, init, token);
      if (version !== generation) throw new SessionError('员工身份已变化。');
    }
    return response;
  }
  return { fetch: authenticatedFetch, clear };
}
export const staffSession = createStaffSession();
