"""Tenant-scoped storage contracts shared by all retrieval routes."""
from dataclasses import dataclass
from datetime import datetime
import hashlib

from ..knowledge_build.lexicon import canonical
from ..knowledge_domain import MAIN_CHAT, require_knowledge_domain


class RetrievalError(RuntimeError):
    def __init__(self,code,status=409):super().__init__(code);self.code=code;self.status=status


# The same explicit filters apply to all three routes, in addition to RLS.
FILTERS="""tenant_id=%s AND index_id=%s
 AND public_scope IN ('customer_summary','public_full')
 AND (valid_from IS NULL OR valid_from<=%s) AND (valid_to IS NULL OR %s<valid_to)
 AND NOT(item_id=ANY(%s) OR knowledge_id=ANY(%s))
 AND EXISTS (SELECT 1 FROM rag.indexes domain_index
   WHERE domain_index.tenant_id=rag.chunks.tenant_id
     AND domain_index.index_id=rag.chunks.index_id
     AND domain_index.knowledge_domain=%s AND domain_index.status='ready')"""
COLUMNS='chunk_id,item_id,knowledge_id,version,chunk_no,category,facet,content_kind,evidence_scope,entity_ids,entity_names,model_tokens,title,content,public_scope,verification_required,valid_from,valid_to,source_reference,source_sha256,locator,asset_ids,chunk_rules,structured,content_sha256,embed_text'


@dataclass(frozen=True)
class RecallScope:
    tenant_id: str
    index_id: str
    now: datetime
    revoked_item_ids: list[str]
    knowledge_domain: str = MAIN_CHAT

    def __post_init__(self):
        require_knowledge_domain(self.knowledge_domain)

    @property
    def params(self):
        # 每个撤销项既可是某一版本的 item_id，也可是整条知识的 knowledge_id（排除其全部版本）。
        return (self.tenant_id,self.index_id,self.now,self.now,self.revoked_item_ids,self.revoked_item_ids,self.knowledge_domain)


async def load_index(database,tenant_id,index_id,settings,*,knowledge_domain=MAIN_CHAT):
    """Admit one immutable ready index before any route or model call."""
    require_knowledge_domain(knowledge_domain)
    async with database.tenant_connection(tenant_id) as connection:
        cursor=await connection.execute('SELECT * FROM rag.indexes WHERE index_id=%s AND tenant_id=%s',(index_id,tenant_id))
        index=await cursor.fetchone()
        if not index or index['status']!='ready':raise RetrievalError('INDEX_NOT_READY')
        if index.get('knowledge_domain') != knowledge_domain:
            raise RetrievalError('INDEX_KNOWLEDGE_DOMAIN_MISMATCH',403)
        if not isinstance(index.get('manifest'),dict) or hashlib.sha256(canonical(index['manifest']).encode()).hexdigest()!=index.get('manifest_sha256'):
            raise RetrievalError('INDEX_MANIFEST_HASH_MISMATCH')
        # Older immutable manifests predate the domain column. Migration labels
        # them from their versioned inputs without rewriting those hashes.
        if index['manifest'].get('knowledge_domain',knowledge_domain) != knowledge_domain:
            raise RetrievalError('INDEX_KNOWLEDGE_DOMAIN_MISMATCH',403)
        if index['purpose']!='release' and not(index['purpose']=='internal_test' and not settings.production and settings.allow_internal_test_index):
            raise RetrievalError('INDEX_PURPOSE_FORBIDDEN')
        if index['embedding_model']!=settings.embedding_model or index['embedding_dimension']!=settings.embedding_dimension:
            raise RetrievalError('INDEX_EMBEDDING_MODEL_MISMATCH')
        cursor=await connection.execute('SELECT * FROM rag.entities WHERE index_id=%s AND tenant_id=%s ORDER BY entity_id',(index_id,tenant_id))
        entities=await cursor.fetchall()
    return index,entities
