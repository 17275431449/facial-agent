-- 只创建新项目命名空间，不修改主项目业务表或知识索引。
CREATE SCHEMA IF NOT EXISTS facial_standalone;
REVOKE ALL ON SCHEMA facial_standalone FROM PUBLIC;
CREATE TABLE IF NOT EXISTS facial_standalone.jobs(
 id uuid PRIMARY KEY, tenant_id text NOT NULL, status text NOT NULL CHECK(status IN ('uploading','queued','running','succeeded','partial','failed','interrupted')),
 payload jsonb NOT NULL, error text,execution_id uuid,expires_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),UNIQUE(tenant_id,id));
CREATE TABLE IF NOT EXISTS facial_standalone.media(
 id uuid PRIMARY KEY,tenant_id text NOT NULL,job_id uuid NOT NULL,photo_id uuid NOT NULL,execution_id uuid,
 kind text NOT NULL CHECK(kind IN ('original','model-input','result-annotated','result-original')),
 object_ref jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,job_id) REFERENCES facial_standalone.jobs(tenant_id,id) ON DELETE RESTRICT);
CREATE INDEX IF NOT EXISTS facial_jobs_queue ON facial_standalone.jobs(tenant_id,status,created_at);
CREATE INDEX IF NOT EXISTS facial_media_job ON facial_standalone.media(job_id);
ALTER TABLE facial_standalone.jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE facial_standalone.jobs FORCE ROW LEVEL SECURITY;
ALTER TABLE facial_standalone.media ENABLE ROW LEVEL SECURITY;
ALTER TABLE facial_standalone.media FORCE ROW LEVEL SECURITY;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='facial_standalone' AND tablename='jobs' AND policyname='institution') THEN
 CREATE POLICY institution ON facial_standalone.jobs USING(tenant_id=public.huamei_current_tenant()) WITH CHECK(tenant_id=public.huamei_current_tenant()); END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='facial_standalone' AND tablename='media' AND policyname='institution') THEN
 CREATE POLICY institution ON facial_standalone.media USING(tenant_id=public.huamei_current_tenant()) WITH CHECK(tenant_id=public.huamei_current_tenant()); END IF;
END $$;
-- Node 只读取索引与治理元数据，知识正文和向量只交给 Python。
CREATE OR REPLACE VIEW facial_standalone.index_metadata WITH(security_barrier=true) AS
 SELECT tenant_id,index_id,build_id,status,purpose,knowledge_domain,manifest_sha256,embedding_model FROM rag.indexes WHERE tenant_id=public.huamei_current_tenant() AND knowledge_domain='facial_analysis';
CREATE OR REPLACE VIEW facial_standalone.knowledge_documents WITH(security_barrier=true) AS
 SELECT tenant_id,build_id,item_id,knowledge_id AS id,version,metadata->>'source_reference' AS source_reference,
 COALESCE(metadata->'source_files','[]'::jsonb) AS source_files FROM rag.index_build_inputs WHERE tenant_id=public.huamei_current_tenant();
