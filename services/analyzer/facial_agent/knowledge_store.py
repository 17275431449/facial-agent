"""Signed shared-pgvector client; legacy reader only for explicit migration checks."""

from dataclasses import dataclass, field
import os
import re

from dotenv import dotenv_values
import psycopg
from psycopg.rows import dict_row

from .knowledge_types import KnowledgeSlice, KnowledgeSnapshot, SOURCE_SHA256, knowledge_value

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from .media import NoRedirect


_knowledge_request = ContextVar('facial_knowledge_request', default=None)


@contextmanager
def bind_knowledge_scope(scope: dict):
    """Called only after the analysis API verified its Node-signed request."""
    required = {'knowledge_domain', 'tenant_id', 'index_id', 'binding_version', 'knowledge_purpose',
                'manifest_sha256', 'embedding_model', 'revoked_item_ids', 'now'}
    if not isinstance(scope, dict) or set(scope) != required:
        raise KnowledgeUnavailable('知识授权上下文不完整')
    if (scope['knowledge_domain'] != 'facial_analysis'
            or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{2,63}', scope['tenant_id'])
            or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', scope['index_id'])
            or type(scope['binding_version']) is not int or scope['binding_version'] < 1
            or scope['knowledge_purpose'] not in {'demo', 'release'}
            or not re.fullmatch(r'[0-9a-f]{64}', scope['manifest_sha256'])
            or not isinstance(scope['embedding_model'], str) or not 1 <= len(scope['embedding_model']) <= 128
            or not isinstance(scope['revoked_item_ids'], list) or len(scope['revoked_item_ids']) > 500
            or any(not isinstance(item, str) or not 1 <= len(item) <= 160 for item in scope['revoked_item_ids'])):
        raise KnowledgeUnavailable('知识授权上下文无效')
    try:
        instant = datetime.fromisoformat(scope['now'].replace('Z', '+00:00'))
        if instant.tzinfo is None:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise KnowledgeUnavailable('知识授权时间无效') from None
    token = _knowledge_request.set({'scope': dict(scope), 'snapshot': None})
    try:
        yield
    finally:
        _knowledge_request.reset(token)


def _request_state():
    state = _knowledge_request.get()
    if state is None:
        raise KnowledgeUnavailable('缺少本次分析的可信知识授权')
    return state


class KnowledgeUnavailable(RuntimeError):
    pass

from .facial_card import canonical, validate_snapshot
from .embedding import QueryEmbedding
from contextlib import contextmanager

class SharedKnowledgeRepository:
    def __init__(self,values):
        self.dsn=values['FACIAL_READER_DATABASE_URL']
        self.tenant=values['FACIAL_TENANT_ID']
        self.allow_demo=values.get('FACIAL_ALLOW_DEMO_KNOWLEDGE')=='true'
        self.embedding=QueryEmbedding(values)
    @classmethod
    def from_env(cls,env_file='.env'):
        return cls({**dotenv_values(env_file,interpolate=False),**os.environ})
    @property
    def embedding_model(self): return self.embedding.model
    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn,connect_timeout=5,row_factory=dict_row,options='-c default_transaction_read_only=on -c statement_timeout=15000') as conn:
            conn.execute("SELECT set_config('app.tenant_id',%s,true)",(self.tenant,))
            yield conn
    def check_ready(self):
        with self.connection() as conn: conn.execute('SELECT 1 FROM rag.indexes LIMIT 1')
    def _load(self):
        scope=_request_state()['scope']
        if scope['tenant_id']!=self.tenant: raise KnowledgeUnavailable('知识机构不匹配')
        with self.connection() as conn:
            index=conn.execute('SELECT * FROM rag.indexes WHERE tenant_id=%s AND index_id=%s',(self.tenant,scope['index_id'])).fetchone()
            if not index or index['status']!='ready' or index['knowledge_domain']!='facial_analysis': raise KnowledgeUnavailable('面部知识索引未就绪')
            if index['embedding_model']!=self.embedding.model or index['embedding_dimension']!=self.embedding.dimension: raise KnowledgeUnavailable('向量模型与现有索引不一致')
            if index['manifest_sha256']!=scope['manifest_sha256'] or index['embedding_model']!=scope['embedding_model'] or hashlib.sha256(canonical(index['manifest']).encode()).hexdigest()!=index['manifest_sha256']: raise KnowledgeUnavailable('知识清单校验失败')
            if index['purpose']!='release' and not (self.allow_demo and index['purpose']=='internal_test'): raise KnowledgeUnavailable('知识用途未获允许')
            if (scope['knowledge_purpose']=='demo')!=(index['purpose']=='internal_test'): raise KnowledgeUnavailable('知识用途不一致')
            build=conn.execute('SELECT * FROM rag.index_build_requests WHERE tenant_id=%s AND build_id=%s',(self.tenant,index['build_id'])).fetchone()
            rows=conn.execute('SELECT * FROM rag.index_build_inputs WHERE tenant_id=%s AND build_id=%s ORDER BY item_id',(self.tenant,index['build_id'])).fetchall()
            count=conn.execute('SELECT count(*) AS n,count(DISTINCT item_id) AS items FROM rag.chunks WHERE tenant_id=%s AND index_id=%s',(self.tenant,index['index_id'])).fetchone()
        if not build or build['status']!='ready' or build['index_id']!=index['index_id'] or build['knowledge_domain']!='facial_analysis' or build['package_id']!=index['package_id'] or build['purpose']!=index['purpose'] or build['inputs_sha256']!=index['manifest']['inputs_sha256']: raise KnowledgeUnavailable('知识构建状态不一致')
        if len(rows)!=build['input_count'] or index['chunk_count']!=20 or count['n']!=20 or count['items']!=20: raise KnowledgeUnavailable('知识条数不一致')
        if any(hashlib.sha256(row['body'].encode()).hexdigest()!=row['body_sha256'] for row in rows): raise KnowledgeUnavailable('知识原文摘要不一致')
        if hashlib.sha256(''.join(row['body_sha256'] for row in rows).encode()).hexdigest()!=build['inputs_sha256']: raise KnowledgeUnavailable('知识构建摘要不一致')
        if index['purpose']=='release' and any(not row['metadata'].get('confirmation_ref') for row in rows): raise KnowledgeUnavailable('知识发布依据缺失')
        data=validate_snapshot(rows)
        if data['knowledge_purpose']!=scope['knowledge_purpose']: raise KnowledgeUnavailable('知识版本用途不一致')
        snapshot=KnowledgeSnapshot(data['knowledge_version'],data['source_sha256'],data['content_sha256'],tuple(KnowledgeSlice(**item) for item in data['items']),data['knowledge_purpose'])
        snapshot.validate()
        return snapshot
    def load_release(self):
        state=_request_state()
        if state['snapshot'] is None: state['snapshot']=self._load()
        return state['snapshot']
    def check_available(self,snapshot):
        current=self._load()
        if current.content_sha256!=snapshot.content_sha256 or current.version!=snapshot.version: raise KnowledgeUnavailable('知识版本已变化')
    def recall(self,queries,snapshot):
        self.check_available(snapshot)
        scope=_request_state()['scope'];results=[]
        for query in queries:
            vector=self.embedding.query(query)
            with self.connection() as conn:
                rows=conn.execute("""SELECT item_id,structured,embedding <=> %s::vector AS distance FROM rag.chunks
                    WHERE tenant_id=%s AND index_id=%s AND public_scope IN ('customer_summary','public_full')
                    AND (valid_from IS NULL OR valid_from<=clock_timestamp()) AND (valid_to IS NULL OR clock_timestamp()<valid_to)
                    AND NOT(item_id=ANY(%s) OR knowledge_id=ANY(%s))
                    ORDER BY distance,chunk_id LIMIT 40""",(json.dumps(vector),self.tenant,scope['index_id'],scope['revoked_item_ids'],scope['revoked_item_ids'])).fetchall()
            matches=[];seen=set()
            for row in rows:
                card=row['structured'].get('facial_knowledge',{});ordinal=card.get('ordinal')
                if type(ordinal) is not int or not 0<=ordinal<20 or ordinal in seen: raise KnowledgeUnavailable('知识候选位置错误')
                if card.get('content_sha256')!=snapshot.content_sha256 or card.get('item')!=knowledge_value(snapshot.items[ordinal]): raise KnowledgeUnavailable('知识候选校验失败')
                seen.add(ordinal);matches.append({'ordinal':ordinal,'score':1-float(row['distance'])})
            results.append(matches)
        return results
