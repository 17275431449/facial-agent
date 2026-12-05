import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import { App, createQueryClient } from './App';
import * as api from './api';
import { Report } from './Report';

function context(status: 'granted' | 'missing' | 'revoked' = 'granted'): api.AnalysisContext {
  return { identity: { subject: 'staff-a', institution_id: 'hospital-a', scope_version: '1' },
    conversation: { id: 'session-a', customer_name: '授权客户', channel: '企微' }, authorization: { status },
    capabilities: { can_start: status === 'granted', can_upload: status === 'granted', can_view_debug: false },
    job: { id: 'job-a', status: 'succeeded', photos: [], report_markdown: '仅当前员工可查看的报告' } };
}
function show() { window.history.replaceState({}, '', '/?conversation_id=session-a'); return render(<QueryClientProvider client={createQueryClient()}><App /></QueryClientProvider>); }
describe('authorized workspace', () => {
  it('reads real authorization and offers no client-side consent checkbox', async () => {
    vi.spyOn(api, 'getContext').mockResolvedValue({ ...context('missing'), job: null });
    const create = vi.spyOn(api, 'createJob');
    show();
    expect(await screen.findByText('尚未取得分析授权')).toBeTruthy();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.queryByRole('button', { name: '载入已授权任务' })).toBeNull();
    expect(create).not.toHaveBeenCalled();
  });
  it('clears the report and task UI when staff access changes', async () => {
    vi.spyOn(api, 'getContext').mockResolvedValue(context());
    vi.spyOn(api, 'getJob').mockResolvedValue(context().job!);
    show();
    expect(await screen.findByText('仅当前员工可查看的报告')).toBeTruthy();
    fireEvent(window, new Event(api.ACCESS_CHANGED));
    expect(await screen.findByText('当前登录或权限已变化')).toBeTruthy();
    await waitFor(() => expect(screen.queryByText('仅当前员工可查看的报告')).toBeNull());
    expect(screen.queryByText('授权客户')).toBeNull();
  });
  it('does not execute report HTML', () => {
    const { container } = render(<Report markdown={'# 报告\n\n<img src="x" onerror="alert(1)">'} />);
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('<img src="x" onerror="alert(1)">')).toBeTruthy();
  });
  it('explains unavailable knowledge before allowing a photo upload or analysis', async () => {
    const pending = { ...context(), capabilities: { ...context().capabilities, knowledge_ready: false, can_start: false, can_upload: false },
      job: { id: 'job-a', status: 'collecting', photos: [] } };
    vi.spyOn(api, 'getContext').mockResolvedValue(pending);
    vi.spyOn(api, 'getJob').mockResolvedValue(pending.job);
    const upload = vi.spyOn(api, 'uploadPhoto'), submit = vi.spyOn(api, 'submitJob');
    show();
    expect(await screen.findByText('面部知识尚未就绪')).toBeTruthy();
    expect(screen.getByText('完成知识向量化并绑定后，即可上传照片和开始分析。')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /点击选择或拖入照片/ })).toBeNull();
    expect(screen.queryByRole('button', { name: '开始分析' })).toBeNull();
    expect(upload).not.toHaveBeenCalled(); expect(submit).not.toHaveBeenCalled();
  });
  it('renders the explicit knowledge failure as a readable staff message', async () => {
    const failed = { ...context().job!, status: 'failed', report_markdown: '', errors: ['FACE_ANALYSIS_KNOWLEDGE_UNAVAILABLE'] };
    vi.spyOn(api, 'getContext').mockResolvedValue({ ...context(), job: failed });
    vi.spyOn(api, 'getJob').mockResolvedValue(failed);
    show();
    expect(await screen.findByText('面部知识尚未就绪，请完成知识向量化并绑定后再分析。')).toBeTruthy();
    expect(screen.queryByText('FACE_ANALYSIS_KNOWLEDGE_UNAVAILABLE')).toBeNull();
  });
});
