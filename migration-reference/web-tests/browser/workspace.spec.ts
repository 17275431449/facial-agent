import { test, expect } from '@playwright/test';
import { deflateSync } from 'node:zlib';
import type { AnalysisJob } from '../../src/api';

const conversationId = '00000000-0000-4000-8000-000000000001';
const jobId = '00000000-0000-4000-8000-000000000002';
function solidPng() {
  const crc = (data: Buffer) => { let value = 0xffffffff; for (const byte of data) { value ^= byte; for (let bit = 0; bit < 8; bit++) value = (value >>> 1) ^ ((value & 1) ? 0xedb88320 : 0); } return (value ^ 0xffffffff) >>> 0; };
  const chunk = (name: string, data: Buffer) => { const body = Buffer.concat([Buffer.from(name), data]); const output = Buffer.alloc(body.length + 8); output.writeUInt32BE(data.length); body.copy(output, 4); output.writeUInt32BE(crc(body), output.length - 4); return output; };
  const header = Buffer.alloc(13); header.writeUInt32BE(480); header.writeUInt32BE(480, 4); header[8] = 8; header[9] = 2;
  const pixels = Buffer.alloc((480 * 3 + 1) * 480, 218); for (let row = 0; row < 480; row++) pixels[row * (480 * 3 + 1)] = 0;
  return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', header), chunk('IDAT', deflateSync(pixels)), chunk('IEND', Buffer.alloc(0))]);
}

test('authorized binary upload, result distinction and access revocation', async ({ page }, info) => {
  const png = solidPng(); let uploaded = false, denied = false;
  let job: AnalysisJob = { id: jobId, status: 'collecting', photos: [] };
  await page.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.pathname === '/api/auth/refresh') return route.fulfill({ json: { access_token: 'synthetic-access', sub: 'staff-a', realm: 'customer', institution_id: 'clinic' } });
    expect(request.headers().authorization).toBe('Bearer synthetic-access');
    if (denied) return route.fulfill({ status: 403, json: { error: { message: '权限已撤回' } } });
    expect(url.searchParams.get('conversation_id')).toBe(conversationId);
    if (url.pathname.endsWith('/context')) return route.fulfill({ json: { data: {
      identity: { subject: 'staff-a', institution_id: 'clinic', scope_version: '1' }, conversation: { id: conversationId, customer_name: '合成测试客户', channel: '企微' },
      authorization: { status: 'granted' }, capabilities: { can_upload: true, can_start: true, can_view_debug: false, can_view_result: true }, job,
    } } });
    if (url.pathname.endsWith('/photos') && request.method() === 'POST') {
      expect(request.headers()['content-type']).toContain('multipart/form-data');
      expect(request.postDataBuffer()?.includes(png)).toBe(true);
      expect(request.postDataBuffer()?.toString()).not.toContain('base64');
      uploaded = true; job = { ...job, photos: [{ photo_id: 'photo-1', media_id: 'photo-1', status: '已上传' }] };
      return route.fulfill({ json: { data: { photo_id: 'photo-1' } } });
    }
    if (url.pathname.endsWith('/submit')) {
      job = { ...job, status: 'succeeded', report_markdown: '# 照片观察\n\n本次未识别出有明确依据的问题。',
        photos: [{ ...job.photos[0], result_media_id: 'result-1', result_kind: 'original', finding_count: 0, annotated_count: 0 }] };
      return route.fulfill({ json: { data: job } });
    }
    if (url.pathname.includes('/photos/')) return route.fulfill({ contentType: 'image/png', body: png });
    return route.fulfill({ json: { data: job } });
  });
  await page.goto(`/facial/?conversation_id=${conversationId}`);
  await expect(page.getByText('已取得独立分析授权')).toBeVisible();
  await page.getByLabel('选择照片').setInputFiles({ name: 'synthetic.png', mimeType: 'image/png', buffer: png });
  await expect(page.getByAltText('待上传照片 1')).toBeVisible();
  await page.getByRole('button', { name: /上传 1 张照片/ }).click();
  await expect.poll(() => uploaded).toBe(true);
  await expect(page.getByRole('button', { name: '开始分析' })).toBeVisible();
  await page.getByRole('button', { name: '开始分析' }).click();
  await expect(page.getByText('原图（未提供标注图）')).toBeVisible();
  await expect(page.getByRole('article', { name: '分析报告' })).toContainText('本次未识别出');
  const download = page.waitForEvent('download'); await page.getByRole('button', { name: '下载报告' }).click();
  expect((await download).suggestedFilename()).toBe('面部分析报告.md');
  await expect(page.getByText('区域标注', { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath('completed-workspace.png'), fullPage: true });
  denied = true; await page.getByRole('button', { name: '刷新状态' }).click();
  await expect(page.getByText('当前登录或权限已变化')).toBeVisible();
  await expect(page.getByRole('article', { name: '分析报告' })).toHaveCount(0);
  await expect(page.getByAltText('照片1原图')).toHaveCount(0);
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length }))).toEqual({ local: 0, session: 0 });
});

test('missing authorization provides no upload or synthetic consent control', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ json: route.request().url().includes('/api/auth/refresh')
    ? { access_token: 'synthetic-access', sub: 'staff-a', realm: 'customer', institution_id: 'clinic' }
    : { data: { identity: { subject: 'staff-a', institution_id: 'clinic', scope_version: '1' }, conversation: { id: conversationId, channel: '企微' },
      authorization: { status: 'missing' }, capabilities: { can_upload: false, can_start: false, can_view_debug: false, can_view_result: false }, job: null } } }));
  await page.goto(`/facial/?conversation_id=${conversationId}`);
  await expect(page.getByText('尚未取得分析授权')).toBeVisible();
  await expect(page.getByRole('checkbox')).toHaveCount(0);
  await expect(page.getByLabel('选择照片')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '载入已授权任务' })).toHaveCount(0);
});
