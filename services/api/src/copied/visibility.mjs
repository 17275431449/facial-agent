import {AsyncLocalStorage} from 'node:async_hooks';
// 将删除登记应用到一次读取的视图上，保留不可变发布包，便于按原版本追溯来源。
// Request-scoped visibility overlay; immutable publication artifacts stay intact.
export const publicationRequestContext = new AsyncLocalStorage();
const normalize = value => String(value || '').trim().replaceAll('\\','/').normalize('NFC');
export function knowledgeRevoked(record={}, deletions=publicationRequestContext.getStore()?.file_deletions || []) {
  // 兼容各类记录 ID 和来源路径；文档级删除也覆盖其子记录及带 # 定位片段的来源。
  const ids=[record.id,record.item_id,record.record_id,record.document_id,record.source_document_id,record.source_record_id,record.knowledge_id].filter(Boolean).map(String);
  const paths=[record.source_reference,record.source_relative_path].filter(Boolean).map(normalize);
  return deletions.some(d => paths.some(p=>(d.source_references||[]).some(source=>p===source || p.startsWith(`${source}#`)))
    || ids.some(id=>(d.record_ids||[]).includes(id) || (d.document_ids||[]).some(doc=>id===doc || id.startsWith(`${doc}:`))));
}
// 视图版本还包含每条规则当前是否生效；即使配置未改，跨过生效/到期时间后缓存也需失效。
export const knowledgeVisibilityRevision = () => {const s=publicationRequestContext.getStore();return s?.chunk_rule_revision?`${s.revocation_revision||0}:${s.chunk_rule_revision}:${(s.chunk_rules||[]).map(r=>(!r.effective_at||Date.parse(r.effective_at)<=Date.now())&&(!r.expires_at||Date.parse(r.expires_at)>Date.now())?'1':'0').join('')}`:s?.revocation_revision||0;};
export function applyKnowledgeRevocations(publication, tenantId, deletions=[]) {
  if(!deletions.length)return publication;
  const result={...(publication||{tenantId,revision:0,package:null}),file_deletions:deletions,revocation_revision:deletions.length};
  if(publication?.package){
    // 先过滤切块，再按保留的证据记录收缩关系和实体，避免留下已无来源支撑的图事实。
    const pkg=publication.package;
    const chunks=(pkg.text_index?.chunks||[]).filter(c=>!knowledgeRevoked(c,deletions));
    const retained=new Set(chunks.map(c=>c.record_id));
    const relationships=(pkg.graph?.relationships||[]).filter(r=>retained.has(r.evidence_record_id));
    const entities=new Set(relationships.flatMap(r=>[r.source,r.target]));
    // Keep only evidence-linked graph facts. Mixed generated summaries cannot
    // be subtracted safely, so only intact evidence-only communities survive.
    const communities=(pkg.graph?.communities||[]).filter(c=>!c.summary && !c.full_content && c.evidence_record_ids?.length && c.evidence_record_ids.every(id=>retained.has(id)));
    result.package={...pkg,text_index:{...pkg.text_index,chunks},
      graph:{...pkg.graph,entities:(pkg.graph?.entities||[]).filter(e=>entities.has(e.id)),relationships,communities},
      media:(pkg.media||[]).filter(m=>!knowledgeRevoked(m,deletions))};
  }
  return result;
}
