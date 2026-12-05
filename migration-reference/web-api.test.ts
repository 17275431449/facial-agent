import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createJob, getContext, readPhoto, uploadPhoto } from './api';
import { staffSession } from './session';
const response = (data: unknown) => new Response(JSON.stringify({ data }), { headers: { 'Content-Type': 'application/json' } });
beforeEach(() => staffSession.clear());
describe('facial API boundary', () => {
  it('sends only the conversation identifier when reusing an authorized task', async () => {
    const transport = vi.spyOn(staffSession, 'fetch').mockResolvedValue(response({ id: 'job-a' }));
    expect(await createJob('session-a')).toEqual({ id: 'job-a' });
    expect(JSON.parse(transport.mock.calls[0][1]!.body as string)).toEqual({ conversation_id: 'session-a' });
  });
  it('uploads original binary bytes as multipart and never encodes photos into JSON', async () => {
    const transport = vi.spyOn(staffSession, 'fetch').mockResolvedValue(response({ photo_id: 'photo-a' }));
    const photo = new File(['image-content'], 'face.png', { type: 'image/png' });
    await uploadPhoto('job-a', 'session-a', photo);
    const init = transport.mock.calls[0][1]!;
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get('photo')).toBe(photo);
    expect(new Headers(init.headers).has('Content-Type')).toBe(false);
  });
  it('rejects invalid binary media and incomplete envelopes', async () => {
    vi.spyOn(staffSession, 'fetch').mockResolvedValueOnce(new Response('<html>login</html>', { headers: { 'Content-Type': 'text/html' } }))
      .mockResolvedValueOnce(new Response('{}', { headers: { 'Content-Type': 'application/json' } }));
    await expect(readPhoto('job-a', 'session-a', 'photo-a')).rejects.toThrow('图片响应格式无效');
    await expect(getContext('session-a')).rejects.toThrow('不完整的响应');
  });
});
