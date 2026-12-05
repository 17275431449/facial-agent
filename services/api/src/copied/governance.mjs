// 从主项目复制条目规则匹配逻辑，避免依赖主项目运行服务。
function rulesForPublicationDocument(document,rules=[]){const id=document.item_id||`${document.id}:v${document.version}`;return rules.filter(rule=>rule.record_id===document.id||rule.record_id===id||String(rule.record_id||'').startsWith(`${id}:`)||String(rule.record_id||'').startsWith(`${id}#`));}
import {knowledgeRevoked} from './visibility.mjs';

export const facialToggleKind='facial_item_toggle_v1';
export const isFacialToggle=rule=>rule.governance_kind===facialToggleKind
  &&typeof rule.enabled==='boolean'&&rule.usage_scope==='public'
  &&Array.isArray(rule.forbidden_terms)&&rule.forbidden_terms.length===0
  &&rule.required_notice===''&&rule.effective_at===''&&rule.expires_at==='';
export const facialItemWithdrawn=(item,deletions)=>knowledgeRevoked(item,deletions)
  ||(item.source_files||[]).some(source=>knowledgeRevoked({source_reference:source.path},deletions));
export function facialItemGovernance(item,{deletions=[],rules=[]}={}) {
  const matching=rulesForPublicationDocument(item,rules);
  const withdrawn=facialItemWithdrawn(item,deletions);
  const legacyRule=matching.some(rule=>!isFacialToggle(rule)||rule.record_id!==item.item_id);
  const rule=matching.find(rule=>rule.record_id===item.item_id);
  return {withdrawn,legacy_rule:legacyRule,enabled:!withdrawn&&!legacyRule&&!matching.some(rule=>!rule.enabled),
    rule_version:Number(rule?.version||0)};
}
export const facialRevokedItems=(documents,governance)=>documents
  .filter(item=>!facialItemGovernance(item,governance).enabled).map(item=>item.item_id);
