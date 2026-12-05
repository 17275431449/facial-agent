"""Explicit one-time demo import. This module is never imported by online analysis."""

import argparse
import ast
from dataclasses import asdict
import hashlib
import json
import os
import re
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .knowledge_types import (
    KnowledgeSlice, KnowledgeSnapshot, SOURCE_SHA256, UPSTREAM_COMMIT, content_digest, knowledge_value, MISSING_CAUSE_PREFIX,
)


def load_source_material(path: Path, version: str, *, normalize_missing_causes=True) -> KnowledgeSnapshot:
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError('原始资料字节哈希不匹配，拒绝导入')
    # Read only literal assignments; never execute the archived Python source.
    values = {}
    for node in ast.parse(raw.decode('utf-8')).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in {'KNOWLEDGE_DOCUMENT', 'KNOWLEDGE_ITEMS'}:
                values[name] = ast.literal_eval(node.value)
    document, names = values['KNOWLEDGE_DOCUMENT'], values['KNOWLEDGE_ITEMS']
    modules = (
        ('面部提升', names[:6]), ('眼周—9C赋源星光眼', names[6:12]),
        ('口周—Vsmile口周年轻化', names[12:16]), ('中轴线—光影骨相中轴线', names[16:]),
    )
    items = []
    for module, module_names in modules:
        section = document.split('### ' + module + '\n', 1)[1]
        body, tail = section.split('高定型：', 1)
        plans = (
            body.split('基础型：', 1)[1].split('\n', 1)[0].strip(),
            body.split('精致型：', 1)[1].split('\n', 1)[0].strip(),
            tail.split('\n', 1)[0].strip(),
        )
        rows = {}
        for line in body.splitlines():
            if line.startswith('|'):
                cells = [value.strip() for value in line.strip('|').split('|')]
                if cells[0] in module_names and cells[0] in rows:
                    raise ValueError('原始资料条目重复')
                rows[cells[0]] = cells[1:]
        for name in module_names:
            cells = rows[name]
            cause = cells[0] if len(cells) == 2 else '' if normalize_missing_causes else MISSING_CAUSE_PREFIX + '，不能仅凭照片确认，需医生面诊评估。'
            items.append(KnowledgeSlice(
                name, module, '照片候选关注区域；实际形态以图片观察与医生评估为准。',
                cause, cells[-1], *plans, cause_available=bool(cause) if normalize_missing_causes else None,
            ))
    snapshot = KnowledgeSnapshot(version, SOURCE_SHA256, content_digest(items), tuple(items))
    snapshot.validate()
    if [item.item_name for item in items] != names:
        raise ValueError('原始资料条目关联不一致')
    return snapshot


def _require_dedicated_database(conn):
    name = conn.execute('SELECT current_database()').fetchone()[0]
    if not name.startswith('facial_agent_'):
        raise ValueError('仅允许导入明确独立的facial_agent_数据库')
    tables = conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema NOT IN "
        "('pg_catalog','information_schema','facial_knowledge') LIMIT 1"
    ).fetchone()
    if tables:
        raise ValueError('目标数据库含其他业务表，拒绝操作')


def apply_migration(conn, migration_path: Path) -> bool:
    raw = Path(migration_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    with conn.transaction():
        _require_dedicated_database(conn)
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('facial-agent-migration-001',0))")
        ledger = conn.execute("SELECT to_regclass('facial_knowledge.schema_migrations')").fetchone()[0]
        if ledger:
            existing = conn.execute(
                'SELECT sha256 FROM facial_knowledge.schema_migrations WHERE version=%s', ('001',),
            ).fetchone()
            if not existing or existing[0] != digest:
                raise ValueError('已应用迁移checksum不匹配，禁止覆盖')
            return False
        conn.execute(raw.decode('utf-8'))
        conn.execute('INSERT INTO facial_knowledge.schema_migrations(version,sha256) VALUES(%s,%s)', ('001', digest))
    return True


def publish_release(conn, snapshot: KnowledgeSnapshot, source_revision: str = UPSTREAM_COMMIT) -> bool:
    snapshot.validate()
    with conn.transaction():
        _require_dedicated_database(conn)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('facial-agent:' + snapshot.version,))
        existing = conn.execute(
            'SELECT source_sha256,content_sha256,purpose,published,source_revision '
            'FROM facial_knowledge.releases WHERE version=%s', (snapshot.version,),
        ).fetchone()
        expected = (snapshot.source_sha256, snapshot.content_sha256, 'demo', True, source_revision)
        if existing:
            if tuple(existing) != expected:
                raise ValueError('同名知识版本已存在且内容或来源不同，禁止覆盖')
            # Verify rows too: matching metadata alone does not prove a complete previous import.
            rows = conn.execute(
                'SELECT i.item_name,p.module,i.current_status,i.cause,i.improve_method,'
                'p.plan_basic,p.plan_exquisite,p.plan_high FROM facial_knowledge.items i '
                'JOIN facial_knowledge.module_plans p ON (i.version,i.module_key)=(p.version,p.module_key) '
                'WHERE i.version=%s ORDER BY i.ordinal', (snapshot.version,),
            ).fetchall()
            if tuple(KnowledgeSlice(*row) for row in rows) != snapshot.items:
                raise ValueError('已导入版本条目校验失败')
            return False
        conn.execute(
            'INSERT INTO facial_knowledge.releases '
            '(version,source_revision,source_sha256,content_sha256,purpose,item_count) VALUES(%s,%s,%s,%s,%s,%s)',
            (snapshot.version, source_revision, snapshot.source_sha256, snapshot.content_sha256, 'demo', 20),
        )
        modules = {}
        for item in snapshot.items:
            if item.module not in modules:
                key = f'module-{len(modules) + 1:02d}'
                modules[item.module] = key
                conn.execute(
                    'INSERT INTO facial_knowledge.module_plans '
                    '(version,module_key,module,plan_basic,plan_exquisite,plan_high) VALUES(%s,%s,%s,%s,%s,%s)',
                    (snapshot.version, key, item.module, item.plan_basic, item.plan_exquisite, item.plan_high),
                )
        for ordinal, item in enumerate(snapshot.items, 1):
            conn.execute(
                'INSERT INTO facial_knowledge.items '
                '(version,item_key,ordinal,module_key,item_name,current_status,cause,improve_method) '
                'VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                (snapshot.version, f'item-{ordinal:02d}', ordinal, modules[item.module], item.item_name,
                 item.current_status, item.cause, item.improve_method),
            )
        rows = conn.execute(
            'SELECT i.item_name,p.module,i.current_status,i.cause,i.improve_method,'
            'p.plan_basic,p.plan_exquisite,p.plan_high FROM facial_knowledge.items i '
            'JOIN facial_knowledge.module_plans p ON (i.version,i.module_key)=(p.version,p.module_key) '
            'WHERE i.version=%s ORDER BY i.ordinal', (snapshot.version,),
        ).fetchall()
        if tuple(KnowledgeSlice(*row) for row in rows) != snapshot.items:
            raise ValueError('导入后字段或关联校验失败，回滚本次导入')
        conn.execute('UPDATE facial_knowledge.releases SET published=true WHERE version=%s', (snapshot.version,))
    return True


def shared_build_inputs(snapshot, *, purpose='demo', approval_reference=None):
    """Explicit migration projection, never loaded by online analysis."""
    snapshot.validate()
    if purpose not in {'demo', 'release'} or (purpose == 'release' and not str(approval_reference or '').strip()):
        raise ValueError('正式知识需要明确的业务批准依据')
    if purpose == 'demo' and approval_reference:
        raise ValueError('演示知识不能携带正式批准依据')
    rows = []
    item_version = 2 if any(item.cause_available is not None for item in snapshot.items) else 1
    for ordinal, item in enumerate(snapshot.items):
        item_id = f'facial-item-{ordinal + 1:02d}:v{item_version}'
        body = json.dumps(knowledge_value(item), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        card = {'ordinal': ordinal, 'item': knowledge_value(item), 'knowledge_version': snapshot.version,
                'knowledge_purpose': purpose, 'source_sha256': snapshot.source_sha256,
                'content_sha256': snapshot.content_sha256}
        metadata = {'public_scope': 'public_full', 'source_reference': f'git:facial-agent/{UPSTREAM_COMMIT}/knowledge_data.py',
                    'source_sha256': snapshot.source_sha256, 'locator': f'item:{ordinal + 1}',
                    'verification_required': purpose == 'demo',
                    'structured_card': {'card_type': 'FacialKnowledgeCard', 'card': card}}
        if approval_reference:
            metadata['confirmation_ref'] = approval_reference
        rows.append({'item_id': item_id, 'knowledge_id': f'facial-item-{ordinal + 1:02d}', 'version': item_version,
                     'content_type': '其他', 'title': item.item_name, 'body': body,
                     'body_sha256': hashlib.sha256(body.encode()).hexdigest(), 'metadata': metadata})
    return rows


def _shared_scope(conn, institution_id):
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{2,63}', institution_id):
        raise ValueError('机构编号无效')
    if not conn.execute("SELECT to_regclass('public.face_analysis_knowledge_bindings')").fetchone()[0]:
        raise ValueError('共库迁移116尚未安装')
    conn.execute("SELECT set_config('app.tenant_id',%s,true)", (institution_id,))
    if not conn.execute('SELECT 1 FROM public.tenants WHERE tenant_id=%s', (institution_id,)).fetchone():
        raise ValueError('机构不存在')


def enqueue_shared_build(conn, snapshot, *, institution_id, requested_by, purpose='demo', approval_reference=None):
    rows = shared_build_inputs(snapshot, purpose=purpose, approval_reference=approval_reference)
    if not requested_by or len(requested_by) > 160:
        raise ValueError('需要明确的导入操作人')
    digest = hashlib.sha256(''.join(row['body_sha256'] for row in rows).encode()).hexdigest()
    identity = hashlib.sha256(json.dumps([institution_id, snapshot.version, snapshot.content_sha256,
        purpose, approval_reference], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()[:24]
    build_id, package_id = f'rbld_facial_{identity}', f'kpub_facial_{identity}'
    build_purpose = 'internal_test' if purpose == 'demo' else 'release'
    with conn.transaction():
        _shared_scope(conn, institution_id)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'facial-knowledge:{institution_id}',))
        existing = conn.execute('SELECT build_id,inputs_sha256,input_count,purpose,knowledge_domain FROM rag.index_build_requests '
            'WHERE build_id=%s AND tenant_id=%s', (build_id, institution_id)).fetchone()
        if existing:
            if tuple(existing) != (build_id, digest, 20, build_purpose, 'facial_analysis'):
                raise ValueError('已导入版本知识域或元信息不一致，禁止覆盖')
            actual = conn.execute('SELECT item_id,knowledge_id,version,content_type,title,body,body_sha256,metadata '
                'FROM rag.index_build_inputs WHERE build_id=%s AND tenant_id=%s ORDER BY item_id', (build_id, institution_id)).fetchall()
            expected = [tuple(row[key] for key in ('item_id','knowledge_id','version','content_type','title','body','body_sha256','metadata')) for row in rows]
            if [tuple(row) for row in actual] != expected:
                raise ValueError('已导入版本内容或元信息不一致，禁止覆盖')
            return {'created': False, 'build_id': build_id, 'package_id': package_id}
        conn.execute('INSERT INTO rag.index_build_requests(build_id,tenant_id,package_id,purpose,knowledge_domain,input_count,inputs_sha256,requested_by) '
            "VALUES(%s,%s,%s,%s,'facial_analysis',20,%s,%s)", (build_id,institution_id,package_id,build_purpose,digest,requested_by))
        for row in rows:
            conn.execute('INSERT INTO rag.index_build_inputs(build_id,tenant_id,item_id,knowledge_id,version,content_type,title,body,body_sha256,metadata) '
                'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (build_id,institution_id,*(row[key] for key in ('item_id','knowledge_id','version','content_type','title','body','body_sha256')),Jsonb(row['metadata'])))
        # Verify the exact content and linkage before the transaction commits.
        actual = conn.execute('SELECT body_sha256,metadata FROM rag.index_build_inputs WHERE build_id=%s AND tenant_id=%s ORDER BY item_id',
            (build_id,institution_id)).fetchall()
        if [tuple(row) for row in actual] != [(row['body_sha256'],row['metadata']) for row in rows]:
            raise ValueError('共库导入后校验失败')
    return {'created': True, 'build_id': build_id, 'package_id': package_id}


def bind_shared_index(conn, *, institution_id, index_id, expected_revision, requested_by,
                      purpose='demo', approval_reference=None, allow_demo=False):
    if purpose not in {'demo','release'} or (purpose == 'demo' and not allow_demo):
        raise ValueError('演示绑定需要显式允许，且不能用于正式业务')
    if (purpose == 'release' and not str(approval_reference or '').strip()) or (purpose == 'demo' and approval_reference):
        raise ValueError('知识批准依据不匹配')
    with conn.transaction():
        _shared_scope(conn,institution_id)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(f'facial-knowledge:{institution_id}',))
        index = conn.execute('SELECT i.build_id,i.purpose,i.status,i.chunk_count,b.status,b.index_id,i.knowledge_domain,b.knowledge_domain FROM rag.indexes i '
            'JOIN rag.index_build_requests b ON b.build_id=i.build_id AND b.tenant_id=i.tenant_id '
            'WHERE i.index_id=%s AND i.tenant_id=%s',(index_id,institution_id)).fetchone()
        expected_purpose = 'internal_test' if purpose == 'demo' else 'release'
        if not index or tuple(index[1:]) != (expected_purpose,'ready',20,'ready',index_id,'facial_analysis','facial_analysis'):
            raise ValueError('目标不是本机构完整就绪的面部知识索引')
        metadata = [row[0] for row in conn.execute('SELECT metadata FROM rag.index_build_inputs WHERE build_id=%s AND tenant_id=%s ORDER BY item_id',
            (index[0],institution_id)).fetchall()]
        if (len(metadata) != 20 or any(row.get('structured_card',{}).get('card_type') != 'FacialKnowledgeCard'
                or row['structured_card']['card'].get('knowledge_purpose') != purpose
                or (purpose == 'release' and row.get('confirmation_ref') != approval_reference) for row in metadata)):
            raise ValueError('知识来源或批准依据不一致')
        current = conn.execute('SELECT revision,index_id,knowledge_purpose,approval_reference FROM face_analysis_knowledge_bindings '
            'WHERE institution_id=%s FOR UPDATE',(institution_id,)).fetchone()
        revision = current[0] if current else 0
        if revision != expected_revision:
            raise ValueError('绑定版本已变化，请重新读取')
        if current and tuple(current[1:]) == (index_id,purpose,approval_reference):
            return revision
        conn.execute('INSERT INTO face_analysis_knowledge_bindings '
            '(institution_id,index_id,revision,knowledge_purpose,approval_reference,updated_by) VALUES(%s,%s,%s,%s,%s,%s) '
            'ON CONFLICT(institution_id) DO UPDATE SET index_id=excluded.index_id,revision=excluded.revision,'
            'knowledge_purpose=excluded.knowledge_purpose,approval_reference=excluded.approval_reference,'
            'updated_by=excluded.updated_by,updated_at=clock_timestamp()',
            (institution_id,index_id,revision+1,purpose,approval_reference,requested_by))
        return revision+1


def main(argv=None):
    parser = argparse.ArgumentParser(description='显式导入20条演示知识；不代表业务或医学批准')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--version')
    parser.add_argument('--migration', type=Path, help='仅新独立数据库首次安装时指定')
    parser.add_argument('--legacy-independent', action='store_true', help='仅保留旧独立库迁移核验，不是线上配置')
    parser.add_argument('--institution', help='共用PostgreSQL中的真实机构编号')
    parser.add_argument('--requested-by', help='明确的操作人/变更单')
    parser.add_argument('--purpose', choices=('demo','release'), default='demo')
    parser.add_argument('--approval-reference', help='正式业务批准记录，不接受演示发布状态代替')
    parser.add_argument('--bind-index', help='构建完成后显式绑定的面部索引')
    parser.add_argument('--expected-revision', type=int, default=0)
    parser.add_argument('--allow-demo', action='store_true')
    parser.add_argument('--apply', action='store_true', help='默认只验证材料；显式写入时指定')
    args = parser.parse_args(argv)
    try:
        if args.bind_index:
            if not args.institution or not args.requested_by or args.legacy_independent or args.migration:
                raise ValueError('绑定参数无效')
            snapshot = None
        else:
            if not args.source or not args.version:
                raise ValueError('缺少原始资料及版本')
            snapshot = load_source_material(args.source, args.version, normalize_missing_causes=not args.legacy_independent)
            if args.institution:
                shared_build_inputs(snapshot, purpose=args.purpose, approval_reference=args.approval_reference)
        if not args.apply:
            print(json.dumps({'status':'validated','apply':False,'purpose':args.purpose,
                'item_count':len(snapshot.items) if snapshot else None},ensure_ascii=False))
            return 0
        dsn = os.environ.get('FACIAL_KNOWLEDGE_IMPORT_DATABASE_URL', '')
        if not dsn:
            raise ValueError('未配置导入专用数据库连接')
        with psycopg.connect(dsn, connect_timeout=5, autocommit=True,
                             application_name='facial-agent-explicit-import',
                             options='-c statement_timeout=15000') as conn:
            if args.institution:
                if args.legacy_independent or args.migration:
                    raise ValueError('共库结构只能由主仓迁移器安装')
                role = conn.execute('SELECT current_user').fetchone()[0]
                if role == 'huamei_migrator':
                    conn.execute('SET ROLE huamei_owner')
                elif role != 'huamei_owner':
                    raise ValueError('共库导入需要专用迁移角色')
                if args.bind_index:
                    revision = bind_shared_index(conn,institution_id=args.institution,index_id=args.bind_index,
                        expected_revision=args.expected_revision,requested_by=args.requested_by,purpose=args.purpose,
                        approval_reference=args.approval_reference,allow_demo=args.allow_demo)
                    print(json.dumps({'status':'bound','revision':revision,'index_id':args.bind_index,'purpose':args.purpose}))
                else:
                    result = enqueue_shared_build(conn,snapshot,institution_id=args.institution,requested_by=args.requested_by,
                        purpose=args.purpose,approval_reference=args.approval_reference)
                    print(json.dumps({**result,'purpose':args.purpose,'status':'queued'},ensure_ascii=False))
                return 0
            if not args.legacy_independent:
                raise ValueError('请选择共库机构；旧库只允许显式迁移核验')
            if args.migration:
                apply_migration(conn, args.migration)
            created = publish_release(conn, snapshot)
        print(json.dumps({'created': created, 'version': snapshot.version, 'purpose': 'demo',
                          'source_sha256': snapshot.source_sha256, 'content_sha256': snapshot.content_sha256,
                          'item_count': len(snapshot.items), 'module_count': 4}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, psycopg.Error):
        # No DSN, source text, SQL parameters or upstream exception strings in operator logs.
        print('知识导入失败；请核对机构、专用角色、批准依据、迁移checksum及原始资料哈希。')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
