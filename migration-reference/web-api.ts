import { SessionError, staffSession } from './session';

export const API_ROOT = '/api/admin/facial-analysis';
export const ACCESS_CHANGED = 'facial:access-changed';

export interface AnalysisPhoto {
  photo_id: string;
  media_id?: string;
  annotation_media_id?: string;
  result_media_id?: string;
  result_kind?: 'original' | 'annotated';
  status?: string;
  message?: string;
  photo_condition?: { label: string; note?: string } | null;
  finding_count?: number;
  annotated_count?: number;
  warnings?: string[];
}
export interface AnalysisJob {
  id: string;
  status: string;
  partial_success?: boolean;
  photos: AnalysisPhoto[];
  report_markdown?: string;
  errors?: string[];
  debug?: unknown;
  submit_after?: string | null;
}
export interface AnalysisContext {
  identity: { subject: string; institution_id: string; scope_version: string };
  conversation: { id: string; customer_id?: string; customer_name?: string; channel?: string };
  authorization: { status: 'granted' | 'missing' | 'revoked'; expires_at?: string };
  capabilities: { can_upload: boolean; can_start: boolean; can_view_debug: boolean; can_view_result?: boolean; knowledge_ready?: boolean };
  job: AnalysisJob | null;
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) { super(message); }
}

async function checkedResponse(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await staffSession.fetch(`${API_ROOT}${path}`, { ...init, headers: { Accept: 'application/json', ...init.headers } });
  } catch (error) {
    if (error instanceof SessionError) window.dispatchEvent(new Event(ACCESS_CHANGED));
    throw error;
  }
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) window.dispatchEvent(new Event(ACCESS_CHANGED));
    const body = await response.json().catch(() => ({}));
    throw new ApiError(typeof body.error === 'string' ? body.error : typeof body.error?.message === 'string' ? body.error.message : typeof body.message === 'string' ? body.message : `请求失败（${response.status}）`, response.status);
  }
  return response;
}
async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await checkedResponse(path, init);
  if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('服务返回了无效响应，请重新登录后重试');
  const body = await response.json();
  if (!body || typeof body !== 'object' || !('data' in body)) throw new Error('服务返回了不完整的响应');
  return body.data as T;
}
export const getContext = (conversationId: string, signal?: AbortSignal) =>
  json<AnalysisContext>(`/context?conversation_id=${encodeURIComponent(conversationId)}`, { signal });
export const getJob = (jobId: string, conversationId: string, signal?: AbortSignal) =>
  json<AnalysisJob>(`/jobs/${encodeURIComponent(jobId)}?conversation_id=${encodeURIComponent(conversationId)}`, { signal });
export const createJob = (conversationId: string, signal?: AbortSignal) =>
  json<AnalysisJob>('/jobs', { method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: conversationId }) });
export const submitJob = (jobId: string, conversationId: string, signal?: AbortSignal) =>
  json<AnalysisJob>(`/jobs/${encodeURIComponent(jobId)}/submit?conversation_id=${encodeURIComponent(conversationId)}`, { method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: '{}' });
export async function uploadPhoto(jobId: string, conversationId: string, file: File, signal?: AbortSignal): Promise<{ photo_id: string }> {
  const body = new FormData(); body.append('photo', file);
  return json(`/jobs/${encodeURIComponent(jobId)}/photos?conversation_id=${encodeURIComponent(conversationId)}`, { method: 'POST', body, signal });
}
export async function readPhoto(jobId: string, conversationId: string, mediaId: string, signal?: AbortSignal): Promise<Blob> {
  const response = await checkedResponse(`/jobs/${encodeURIComponent(jobId)}/photos/${encodeURIComponent(mediaId)}?conversation_id=${encodeURIComponent(conversationId)}`, { signal, headers: { Accept: 'image/jpeg,image/png' } });
  if (!/^image\/(jpeg|png)(;|$)/i.test(response.headers.get('content-type') || '')) throw new Error('图片响应格式无效');
  const image = await response.blob();
  if (!image.size || image.size > 15 * 1024 * 1024) throw new Error('图片响应大小无效');
  return image;
}

export function contextScope(context: AnalysisContext): string {
  return JSON.stringify([context.identity, context.conversation.id, context.authorization, context.capabilities]);
}
