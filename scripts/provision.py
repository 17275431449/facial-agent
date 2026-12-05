"""独立项目的显式建表与受限账号初始化，不修改主项目文件。"""
from pathlib import Path
import argparse,os,secrets,json
from urllib.parse import urlsplit,urlunsplit,quote
from dotenv import dotenv_values
import psycopg
from psycopg import sql
ROOT=Path(__file__).resolve().parents[1]

def provision(dsn,values):
    with psycopg.connect(dsn,connect_timeout=5) as conn:
        for name,key in [('facial_app','FACIAL_DATABASE_URL'),('facial_reader','FACIAL_READER_DATABASE_URL')]:
            u=urlsplit(values[key]);password=__import__('urllib.parse',fromlist=['unquote']).unquote(u.password)
            if conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(name,)).fetchone():
                # 账号已存在时不轮换密码，也不覆盖其他部署的凭据。
                pass
            else: conn.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS').format(sql.Identifier(name),sql.Literal(password)))
        database=conn.execute('SELECT current_database()').fetchone()[0]
        conn.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO facial_app,facial_reader').format(sql.Identifier(database)))
        conn.execute((ROOT/'db/001_standalone.sql').read_text())
        conn.execute('GRANT USAGE ON SCHEMA public,facial_standalone TO facial_app')
        conn.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON facial_standalone.jobs,facial_standalone.media TO facial_app')
        conn.execute('GRANT SELECT ON facial_standalone.index_metadata,facial_standalone.knowledge_documents,public.face_analysis_knowledge_bindings,public.knowledge_intake_state TO facial_app')
        conn.execute('GRANT USAGE ON SCHEMA public,rag TO facial_reader')
        conn.execute('GRANT SELECT ON rag.indexes,rag.index_build_requests,rag.index_build_inputs,rag.chunks TO facial_reader')
        conn.execute('GRANT EXECUTE ON FUNCTION public.huamei_current_tenant() TO facial_app,facial_reader')

    for key in ['FACIAL_DATABASE_URL','FACIAL_READER_DATABASE_URL']:
        with psycopg.connect(values[key],connect_timeout=5) as test:test.execute('SELECT 1')

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,help='首次配置时只读导入主项目 deploy/local/.env');p.add_argument('--apply',action='store_true');a=p.parse_args()
    env_path=ROOT/'.env';existing=env_path.exists()
    if a.source and existing: raise ValueError('已有 .env，不覆盖；再次初始化时使用 SETUP_DATABASE_URL 和 --apply')
    values=dict(dotenv_values(ROOT/'.env.example'))
    if existing: values.update(dotenv_values(env_path))
    dsn=os.environ.get('SETUP_DATABASE_URL','')
    if a.source:
        base=dotenv_values(a.source);dsn=base['HUAMEI_BOOTSTRAP_DATABASE_URL'];u=urlsplit(dsn)
        values['FACIAL_TENANT_ID']=base['HUAMEI_DEFAULT_TENANT_ID']
        for key,value in base.items():
            if key.startswith('HUAMEI_EMBEDDING_') or key=='HUAMEI_FIELD_ENCRYPTION_KEYRING_JSON':values[key]=value
        for role,key in [('facial_app','FACIAL_DATABASE_URL'),('facial_reader','FACIAL_READER_DATABASE_URL')]:
            password=secrets.token_urlsafe(32);host=u.hostname or '';host='['+host+']' if ':' in host else host
            values[key]=urlunsplit((u.scheme,role+':'+quote(password,safe='')+'@'+host+(':'+str(u.port) if u.port else ''),u.path,u.query,''))
        for key in ['FACIAL_LOGIN_PASSWORD','FACIAL_SESSION_SECRET','FACIAL_SERVICE_AUTH_SECRET','FACIAL_ARTIFACT_SECRET']:values[key]=secrets.token_urlsafe(32)
        import base64
        values['FACIAL_REPORT_KEYRING_JSON']=json.dumps({'active_key_id':'v1','keys':{'v1':base64.b64encode(secrets.token_bytes(32)).decode()}},separators=(',',':'))
        for font in ['/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc','/System/Library/Fonts/STHeiti Medium.ttc']:
            if Path(font).exists():values['FACIAL_FONT_PATH']=font;break
    if not dsn:raise ValueError('请提供 SETUP_DATABASE_URL，或首次使用 --source 指定主项目配置文件')
    if not a.apply:
        print('预检：将创建 facial_standalone schema、facial_app/facial_reader 账号，仅授予必要权限；不修改主项目表内容。加 --apply 执行。');return
    lines=[]
    for key,value in values.items():
        value=value or ''
        if '\n' in value or '\r' in value:raise ValueError('配置不支持换行')
        if "'" not in value:lines.append(key+"='"+value+"'")
        elif '"' not in value:lines.append(key+'="'+value+'"')
        else:raise ValueError('配置同时包含单双引号')
    provision(dsn,values)
    if not existing:
        fd=os.open(env_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:
            f.write('\n'.join(lines)+'\n')
    print('独立数据库空间和账号已就绪。配置保存在 .env，未输出任何密钥；请运行 npm run check。')
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('初始化失败：'+type(exc).__name__+'；请检查连接、权限和配置。');raise SystemExit(1)
