import { useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Card, Empty, Input, Space, Spin, Tag } from 'antd';
import { ACCESS_CHANGED, ApiError, contextScope, createJob, getContext, getJob, submitJob, uploadPhoto, type AnalysisContext, type AnalysisJob } from './api';
import { downloadText, preparePhoto, validateFiles, type LocalPhoto } from './photos';
import { PrivatePhoto } from './PrivatePhoto';
import { Report } from './Report';
import { staffSession } from './session';

const states: Record<string, string> = {
  needs_photos: '等待照片', collecting: '收集照片中', queued: '等待分析', running: '正在分析',
  succeeded: '分析完成', partial: '部分完成', failed: '分析失败', cancelled: '已取消', unknown: '状态待核实',
};
const pendingStates = new Set(['needs_photos', 'collecting', 'queued', 'running', 'unknown']);
const collectingStates = new Set(['needs_photos', 'collecting']);
const knowledgeUnavailable = '面部知识尚未就绪，请完成知识向量化并绑定后再分析。';
const jobErrorMessage = (code: string) => code === 'FACE_ANALYSIS_KNOWLEDGE_UNAVAILABLE' ? knowledgeUnavailable : code;
export function createQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0, gcTime: 0, refetchOnWindowFocus: true }, mutations: { retry: false } } });
}

function ScopedWorkspace({ context, refreshContext }: { context: AnalysisContext; refreshContext: () => void }) {
  const [client] = useState(createQueryClient);
  useEffect(() => () => { void client.cancelQueries(); client.clear(); }, [client]);
  return <QueryClientProvider client={client}><Workspace context={context} refreshContext={refreshContext} /></QueryClientProvider>;
}

export function Workspace({ context, refreshContext }: { context: AnalysisContext; refreshContext: () => void }) {
  const client = useQueryClient();
  const [jobId, setJobId] = useState(context.job?.id || '');
  const [files, setFiles] = useState<LocalPhoto[]>([]);
  const filesRef = useRef<LocalPhoto[]>([]);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const controller = useRef(new AbortController());
  const selectionVersion = useRef(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const query = useQuery({ queryKey: ['job', jobId], queryFn: ({ signal }) => getJob(jobId, context.conversation.id, signal), enabled: Boolean(jobId),
    initialData: jobId === context.job?.id ? context.job : undefined,
    refetchInterval: data => pendingStates.has(data.state.data?.status || '') ? 3000 : 15000 });
  // On a failed permission/status refresh, no old report or editable task stays visible.
  const job = query.isError ? undefined : query.data;
  const authorized = context.authorization.status === 'granted';
  const canUpload = authorized && context.capabilities.can_upload && Boolean(job && collectingStates.has(job.status));
  const canSubmit = authorized && context.capabilities.can_start && Boolean(job && collectingStates.has(job.status) && job.photos.length);
  useEffect(() => { if (context.job?.id) setJobId(context.job.id); }, [context.job?.id]);
  useEffect(() => { controller.current = new AbortController(); return () => {
    controller.current.abort(); selectionVersion.current += 1;
    filesRef.current.forEach(photo => URL.revokeObjectURL(photo.url)); filesRef.current = [];
  }; }, []);
  const replaceFiles = (next: LocalPhoto[]) => { filesRef.current = next; setFiles(next); };
  const updateJob = (next: AnalysisJob) => { client.setQueryData(['job', next.id], next); setJobId(next.id); };
  async function selectFiles(selected: File[]) {
    if (busy || reading || !canUpload || !selected.length) return;
    const version = ++selectionVersion.current; const additions: LocalPhoto[] = [];
    setError(''); setReading(true);
    try {
      validateFiles([...filesRef.current.map(item => item.file), ...selected], job?.photos.length || 0);
      for (const file of selected) additions.push(await preparePhoto(file));
      if (controller.current.signal.aborted || version !== selectionVersion.current) { additions.forEach(photo => URL.revokeObjectURL(photo.url)); return; }
      replaceFiles([...filesRef.current, ...additions]);
    } catch (reason) { additions.forEach(photo => URL.revokeObjectURL(photo.url)); if (!controller.current.signal.aborted) setError((reason as Error).message); }
    finally { if (!controller.current.signal.aborted) setReading(false); }
  }
  async function runAction(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try { await action(); }
    catch (reason) { if (!controller.current.signal.aborted) setError((reason as Error).message); }
    finally { if (!controller.current.signal.aborted) { setBusy(false); refreshContext(); } }
  }
  async function sendPhotos() {
    if (!job || !canUpload) return;
    await runAction(async () => {
      for (const photo of [...filesRef.current]) {
        await uploadPhoto(job.id, context.conversation.id, photo.file, controller.current.signal);
        if (controller.current.signal.aborted) return;
        URL.revokeObjectURL(photo.url); replaceFiles(filesRef.current.filter(item => item !== photo));
      }
      updateJob(await getJob(job.id, context.conversation.id, controller.current.signal));
      setNotice('照片已上传。分析进度以当前任务状态为准。');
    });
  }
  return <div className="workspace">
    <Card className="context-card">
      <div className="context-summary"><div><span className="eyebrow">当前客户</span><h2>{context.conversation.customer_name || '当前会话客户'}</h2>
        <p>会话 {context.conversation.id}</p></div><Space wrap><Tag>{context.conversation.channel || '已绑定会话'}</Tag>
          <Tag color={authorized ? 'green' : 'orange'}>{authorized ? '已取得独立分析授权' : context.authorization.status === 'revoked' ? '分析授权已撤回' : '尚未取得分析授权'}</Tag></Space></div>
      {!authorized && <Alert type="warning" title="请先在客户会话中取得有效的面部分析授权。" description="工作台读取服务端授权记录，不能代客户同意。" showIcon />}
      {context.capabilities.knowledge_ready === false && <Alert type="warning" title="面部知识尚未就绪" description="完成知识向量化并绑定后，即可上传照片和开始分析。" showIcon />}
    </Card>
    {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
    {notice && <Alert type="success" title={notice} showIcon />}
    {query.isError && <Alert type="error" title="任务暂时无法读取" description={query.error.message} action={<Button onClick={() => void query.refetch()}>重新读取</Button>} />}
    {!jobId ? <Card><Empty description={authorized ? '此会话还未绑定可用分析任务' : '获得有效授权后可继续'}>
      {authorized && context.capabilities.can_start && <Button type="primary" loading={busy} onClick={() => void runAction(async () => updateJob(await createJob(context.conversation.id, controller.current.signal)))}>载入已授权任务</Button>}
    </Empty></Card> : !job && !query.isError ? <Card><Spin aria-label="正在读取分析任务" /></Card> : job && <>
      <div className="job-heading"><div><span className="eyebrow">分析任务</span><span className="task-id">{job.id}</span></div>
        <Space><Tag color={job.status === 'succeeded' ? 'green' : job.status === 'failed' ? 'red' : 'processing'}>{states[job.status] || '状态待核实'}</Tag>
          <Button onClick={() => void query.refetch()} loading={query.isFetching}>刷新状态</Button></Space></div>
      <div className="workspace-grid">
        <Card title="照片" extra={<span className="muted">{job.photos.length} / 3 张</span>}>
          {context.capabilities.can_view_result !== false && job.photos.length > 0 && <div className="photo-grid">{job.photos.map((photo, index) => <figure key={photo.photo_id}>
            <PrivatePhoto jobId={job.id} conversationId={context.conversation.id} mediaId={photo.media_id || photo.photo_id} label={`照片${index + 1}原图`} />
            <figcaption><strong>照片 {index + 1}</strong><span>{photo.photo_condition?.label || photo.status || '已上传'}</span>
              {photo.photo_condition?.note && <p>{photo.photo_condition.note}</p>}{photo.message && <p>{photo.message}</p>}</figcaption>
          </figure>)}</div>}
          {canUpload && job.photos.length < 3 && <>
            <input ref={fileInput} className="visually-hidden" type="file" accept="image/jpeg,image/png" multiple aria-label="选择照片" disabled={busy || reading}
              onChange={event => { void selectFiles(Array.from(event.currentTarget.files || [])); event.currentTarget.value = ''; }} />
            <button type="button" className="drop-zone" disabled={busy || reading} onClick={() => fileInput.current?.click()}
              onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); void selectFiles(Array.from(event.dataTransfer.files)); }}>
              <span className="upload-symbol" aria-hidden="true">＋</span><strong>{reading ? '正在检查照片…' : '点击选择或拖入照片'}</strong>
              <span>1–3 张静态 JPG 或 PNG · 每张不超过 5 MB</span>
            </button>
            {files.length > 0 && <div className="photo-grid local-photos">{files.map((photo, index) => <figure key={photo.url}>
              <img src={photo.url} alt={`待上传照片 ${index + 1}`} /><figcaption><span>{photo.file.name}</span><Button size="small" disabled={busy}
                onClick={() => { URL.revokeObjectURL(photo.url); replaceFiles(filesRef.current.filter(item => item !== photo)); }}>移除</Button></figcaption>
            </figure>)}</div>}
            <Button type="primary" block disabled={!files.length || reading} loading={busy} onClick={() => void sendPhotos()}>上传 {files.length || ''} 张照片</Button>
          </>}
          <p className="muted photo-note">请使用客户已授权提供的照片。上传成功后会显示在当前任务中。</p>
          {canSubmit && <Button block disabled={files.length > 0 || reading} loading={busy} onClick={() => void runAction(async () => {
            updateJob(await submitJob(job.id, context.conversation.id, controller.current.signal)); setNotice('分析请求已提交，请查看任务状态。');
          })}>开始分析</Button>}
          {job.submit_after && collectingStates.has(job.status) && <p className="muted">自动分析预计于 {new Date(job.submit_after).toLocaleTimeString()} 提交，追加照片后的时间以服务端为准。</p>}
        </Card>
        <Card title="分析结果" className="result-card">
          {job.errors?.length ? <Alert type="warning" title="请核对处理结果" description={job.errors.map(jobErrorMessage).join('；')} showIcon /> : null}
          {job.partial_success && <Alert type="warning" title="部分照片已完成，请逐张核对状态和提示。" showIcon />}
          {context.capabilities.can_view_result !== false && job.photos.some(photo => photo.result_media_id) && <div className="photo-grid">{job.photos.filter(photo => photo.result_media_id).map(photo => <figure key={photo.photo_id}>
            <PrivatePhoto jobId={job.id} conversationId={context.conversation.id} mediaId={photo.result_media_id!} label={`照片${job.photos.indexOf(photo) + 1}${photo.result_kind === 'original' ? '原图' : '标注图'}`} />
            <figcaption><strong>{photo.result_kind === 'original' ? '原图（未提供标注图）' : '区域标注'}</strong><span>观察 {photo.finding_count ?? 0} 项 · 标注 {photo.annotated_count ?? 0} 项</span>
              {photo.warnings?.map(warning => <p key={warning}>{warning}</p>)}</figcaption>
          </figure>)}</div>}
          {context.capabilities.can_view_result !== false && job.report_markdown ? <>
            <div className="report-actions"><Button onClick={() => downloadText(job.report_markdown!, '面部分析报告.md')}>下载报告</Button>
              <Button onClick={() => void navigator.clipboard.writeText(job.report_markdown!).then(() => setNotice('报告已复制。')).catch(() => setError('无法访问剪贴板，请下载报告。'))}>复制报告</Button></div>
            <Report markdown={job.report_markdown} />
          </> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={job.status === 'running' ? '正在分析照片，请稍候' : job.status === 'queued' ? '任务已排队，完成后将在这里展示结果' : job.status === 'failed' ? '分析未完成，请查看任务提示' : '照片分析完成后将在这里展示报告'} />}
          <p className="result-note">结果供员工核对，由员工在企微确认发送。</p>
        </Card>
      </div>
    </>}
  </div>;
}

export function App() {
  const client = useQueryClient();
  const initialId = new URLSearchParams(window.location.search).get('conversation_id') || '';
  const [conversationId, setConversationId] = useState(initialId);
  const [input, setInput] = useState(initialId);
  const [accessDenied, setAccessDenied] = useState(false);
  const context = useQuery({ queryKey: ['context', conversationId], queryFn: ({ signal }) => getContext(conversationId, signal),
    enabled: Boolean(conversationId) && !accessDenied, refetchInterval: 15000 });
  useEffect(() => {
    const stop = () => { staffSession.clear(); setAccessDenied(true); void client.cancelQueries(); client.clear(); };
    for (const name of [ACCESS_CHANGED, 'huamei:identity-changed', 'huamei:session-stopped', 'huamei:permission-denied']) window.addEventListener(name, stop);
    return () => { for (const name of [ACCESS_CHANGED, 'huamei:identity-changed', 'huamei:session-stopped', 'huamei:permission-denied']) window.removeEventListener(name, stop); };
  }, [client]);
  function openConversation() { void client.cancelQueries(); client.clear(); setAccessDenied(false); setConversationId(input.trim()); }
  const denied = accessDenied || context.error instanceof ApiError && [401, 403].includes(context.error.status);
  return <main>
    <header className="page-header"><div className="brand-mark" aria-hidden="true">H</div><div><span className="eyebrow">华美 · 员工工作台</span><h1>面部分析</h1></div><a href="/login?next=%2Fadvisor%2F%3Fworkspace%3Doperations">员工登录</a></header>
    <div className="intro"><h2>从照片到清晰的沟通依据</h2><p>绑定客户会话，核对授权并查看照片分析结果。</p></div>
    <Card className="conversation-picker"><form onSubmit={event => { event.preventDefault(); openConversation(); }}>
      <label htmlFor="conversation-id">企微会话编号</label><Space.Compact className="conversation-input"><Input id="conversation-id" value={input} onChange={event => setInput(event.target.value)} placeholder="输入企微会话编号，或从客户工作台打开" maxLength={128} autoComplete="off" />
        <Button type="primary" htmlType="submit" disabled={!input.trim()}>打开会话</Button></Space.Compact></form></Card>
    {denied ? <Alert type="warning" showIcon title="当前登录或权限已变化" description="照片、报告和未提交内容已从本页清除。请重新验证员工身份。" action={<Button href="/login?next=%2Fadvisor%2F%3Fworkspace%3Doperations">员工登录</Button>} />
      : context.isError ? <Alert type="error" title="无法读取会话" description={context.error.message} action={<Button onClick={() => void context.refetch()}>重试</Button>} />
        : conversationId && !context.data ? <div className="loading"><Spin aria-label="正在验证会话权限" /></div>
          : context.data ? <ScopedWorkspace key={contextScope(context.data)} context={context.data} refreshContext={() => void context.refetch()} />
            : <Card><Empty description="选择已存在的客户会话后开始" /></Card>}
    <footer>照片分析工作台 · 仅限获授权员工使用</footer>
  </main>;
}
