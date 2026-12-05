import { describe, expect, it, vi } from 'vitest';
import { createStaffSession } from './session';
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const identity = (token: string, subject = 'staff-a') => ({ access_token: token, sub: subject, realm: 'customer', institution_id: 'hospital-a' });
describe('staff IAM session', () => {
  it('restores the cookie session once and retries expired concurrent requests with one refresh', async () => {
    let refreshes = 0;
    const transport = vi.fn(async (path: RequestInfo | URL, init?: RequestInit) => {
      if (path === '/api/auth/refresh') { refreshes += 1; return json(identity(refreshes === 1 ? 'old' : 'new')); }
      const authorization = new Headers(init?.headers).get('Authorization');
      return json({}, authorization === 'Bearer old' ? 401 : 200);
    });
    const session = createStaffSession(transport);
    const responses = await Promise.all([session.fetch('/api/test/a'), session.fetch('/api/test/b')]);
    expect(responses.map(response => response.status)).toEqual([200, 200]);
    expect(refreshes).toBe(2);
    const refreshCall = transport.mock.calls.find(([path]) => path === '/api/auth/refresh')!;
    expect(refreshCall[1]).toMatchObject({ method: 'POST', body: '{}', credentials: 'same-origin', redirect: 'error', cache: 'no-store' });
    expect(new Headers(refreshCall[1]?.headers).has('Authorization')).toBe(false);
  });
  it('rejects a refresh cookie belonging to another employee', async () => {
    let refreshes = 0;
    const session = createStaffSession(vi.fn(async path => path === '/api/auth/refresh'
      ? json(identity('access', ++refreshes === 1 ? 'staff-a' : 'staff-b')) : json({}, 401)));
    await expect(session.fetch('/api/test')).rejects.toThrow('员工或机构已变化');
  });
  it('does not resurrect an old response after session clearing', async () => {
    let finish!: (response: Response) => void;
    const session = createStaffSession(vi.fn(async path => path === '/api/auth/refresh' ? json(identity('access')) : new Promise<Response>(resolve => { finish = resolve; })));
    const work = session.fetch('/api/test');
    await vi.waitFor(() => expect(finish).toBeTypeOf('function'));
    session.clear(); finish(json({ private: 'old photo' }));
    await expect(work).rejects.toThrow('员工身份已变化');
  });
});
