"""Dedicated signed facial recall over the common immutable rag store.

This route deliberately does not use ordinary chat query planning or hybrid
ranking. Its caller retains the five-candidate semantic review contract.
"""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import time
from typing import Literal
from types import SimpleNamespace

from fastapi import Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..db import tenant_connection
from ..knowledge_build.facial_card import validate_snapshot
from ..knowledge_build.indexer import validate_inputs
from ..knowledge_domain import FACIAL_ANALYSIS
from ..model_gateway import EmbeddingClient
from ..runtime_content import content_scope
from ..service_auth import ServiceTokenError, verify_service_token
from .dense import recall_dense
from .repository import RecallScope, RetrievalError, load_index


class FacialKnowledgeScope(BaseModel):
    knowledge_domain: Literal['facial_analysis']
    model_config = ConfigDict(extra='forbid', strict=True)
    tenant_id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{2,63}$')
    index_id: str = Field(pattern=r'^[A-Za-z0-9_.:-]{1,128}$')
    binding_version: int = Field(ge=1)
    knowledge_purpose: Literal['demo', 'release']
    manifest_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    embedding_model: str = Field(min_length=1, max_length=128)
    revoked_item_ids: list[str] = Field(max_length=500)
    now: str

    @field_validator('now')
    @classmethod
    def timestamp(cls, value):
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if instant.tzinfo is None:
            raise ValueError('timezone required')
        return value

    @field_validator('revoked_item_ids')
    @classmethod
    def identifiers(cls, value):
        if any(not 1 <= len(item) <= 160 for item in value):
            raise ValueError('item id invalid')
        return value


class FacialRetrievalRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scope: FacialKnowledgeScope
    operation: Literal['snapshot', 'check', 'recall']
    queries: list[str] = Field(max_length=100)

    @field_validator('queries')
    @classmethod
    def queries_bounded(cls, value):
        if any(not text.strip() or len(text) > 1500 for text in value):
            raise ValueError('query invalid')
        return value


async def load_facial_snapshot(database, scope, settings):
    if getattr(scope,'knowledge_domain',None) != FACIAL_ANALYSIS:
        raise RetrievalError('FACIAL_KNOWLEDGE_SCOPE_MISMATCH',403)
    index, _ = await load_index(database, scope.tenant_id, scope.index_id, settings,
                               knowledge_domain=FACIAL_ANALYSIS)
    if (index['manifest_sha256'] != scope.manifest_sha256 or index['embedding_model'] != scope.embedding_model
            or (scope.knowledge_purpose == 'demo') != (index['purpose'] == 'internal_test')):
        raise RetrievalError('FACIAL_KNOWLEDGE_SCOPE_MISMATCH')
    async with database.tenant_connection(scope.tenant_id) as conn:
        request = await (await conn.execute(
            'SELECT * FROM rag.index_build_requests WHERE tenant_id=%s AND build_id=%s',
            (scope.tenant_id, index['build_id']))).fetchone()
        rows = await (await conn.execute(
            'SELECT * FROM rag.index_build_inputs WHERE tenant_id=%s AND build_id=%s ORDER BY item_id',
            (scope.tenant_id, index['build_id']))).fetchall()
        chunks = await (await conn.execute(
            'SELECT count(*) AS n,count(DISTINCT item_id) AS items FROM rag.chunks WHERE tenant_id=%s AND index_id=%s',
            (scope.tenant_id,scope.index_id))).fetchone()
    if (not request or request['status'] != 'ready' or request['index_id'] != scope.index_id or index['chunk_count'] != 20
            or request['package_id'] != index['package_id'] or request['purpose'] != index['purpose']
            or request['inputs_sha256'] != index['manifest'].get('inputs_sha256')
            or not chunks or chunks['n'] != 20 or chunks['items'] != 20):
        raise RetrievalError('FACIAL_KNOWLEDGE_NOT_READY')
    try:
        validate_inputs(request, rows)
        snapshot = validate_snapshot(rows)
        if snapshot['knowledge_purpose'] != scope.knowledge_purpose:
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise RetrievalError('FACIAL_KNOWLEDGE_INTEGRITY_INVALID') from None
    return index, snapshot


async def facial_retrieve(payload, *, settings, database, embedding=None):
    if payload.operation == 'recall' and embedding is None:
        async with EmbeddingClient(settings) as client:
            return await facial_retrieve(payload, settings=settings, database=database, embedding=client)
    scope = payload.scope
    index, snapshot = await load_facial_snapshot(database, scope, settings)
    result = {'index_id': scope.index_id, 'version': snapshot['knowledge_version'],
              'knowledge_domain': FACIAL_ANALYSIS,
              'knowledge_purpose': snapshot['knowledge_purpose'],
              'source_sha256': snapshot['source_sha256'], 'content_sha256': snapshot['content_sha256']}
    if payload.operation == 'snapshot':
        result['items'] = snapshot['items']
    if payload.operation != 'recall':
        if payload.queries:
            raise RetrievalError('FACIAL_RETRIEVAL_QUERIES_FORBIDDEN', 400)
        return result
    # Expiration is evaluated at actual retrieval time, not the older task time.
    recall_scope = RecallScope(scope.tenant_id, scope.index_id, datetime.now(timezone.utc), scope.revoked_item_ids,
                              knowledge_domain=FACIAL_ANALYSIS)
    started = time.monotonic()
    result['results'] = []
    # This signed endpoint runs independently of Turn. Query embeddings still
    # require the requesting tenant's published source-PII policy before I/O.
    async with content_scope(scope.tenant_id, database=database):
        for query in payload.queries:
            rows = await recall_dense(database, embedding, {'query': query, 'facets': []}, recall_scope,
                started=started, budget=55, timings={'embedding_ms': [], 'vector_sql_ms': []})
            matches = []
            seen = set()
            for row in rows:
                card = row.get('structured', {}).get('facial_knowledge', {})
                ordinal = card.get('ordinal')
                if (type(ordinal) is not int or not 0 <= ordinal < 20 or ordinal in seen
                        or card.get('content_sha256') != snapshot['content_sha256']
                        or card.get('item') != snapshot['items'][ordinal]):
                    raise RetrievalError('FACIAL_KNOWLEDGE_CHUNK_INVALID')
                matches.append({'ordinal': ordinal, 'score': 1 - float(row['distance'])})
                seen.add(ordinal)
            result['results'].append(matches)
    return result


def install_facial_retrieval(app, settings):
    gate = asyncio.Semaphore(settings.max_concurrency)

    @app.post('/internal/v1/retrieval/facial')
    async def facial_retrieval(request: Request, authorization: str | None = Header(default=None)):
        secret = getattr(settings, 'facial_retrieval_secret', '')
        if len(secret) < 32:
            raise HTTPException(503, detail={'code': 'FACIAL_RETRIEVAL_NOT_CONFIGURED'})
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 196608:
                raise HTTPException(413, detail={'code': 'FACIAL_RETRIEVAL_TOO_LARGE'})
            raw.extend(part)
        try:
            parsed = json.loads(raw)
            tenant = parsed['scope']['tenant_id']
            if not authorization or not authorization.lower().startswith('bearer '):
                raise ValueError()
            claims = verify_service_token(authorization[7:].strip(), secret,
                audience='huamei-agent.facial-retrieval', tenant_id=tenant,
                authorization_context_hash=hashlib.sha256(raw).hexdigest())
            if claims.subject != 'facial-agent':
                raise ValueError()
        except (ServiceTokenError, ValueError, KeyError, TypeError):
            raise HTTPException(401, detail={'code': 'AUTH_INVALID'}) from None
        try:
            payload = FacialRetrievalRequest.model_validate(parsed)
        except ValidationError:
            raise HTTPException(400, detail={'code': 'FACIAL_RETRIEVAL_INVALID'}) from None
        try:
            await asyncio.wait_for(gate.acquire(), timeout=.25)
        except TimeoutError:
            raise HTTPException(429, detail={'code': 'FACIAL_RETRIEVAL_OVERLOADED'}) from None
        try:
            async with asyncio.timeout(60):
                return await facial_retrieve(payload, settings=settings,
                    database=SimpleNamespace(tenant_connection=tenant_connection))
        except RetrievalError as exc:
            raise HTTPException(exc.status, detail={'code': exc.code}) from None
        except Exception:
            raise HTTPException(502, detail={'code': 'FACIAL_RETRIEVAL_UNAVAILABLE'}) from None
        finally:
            gate.release()
