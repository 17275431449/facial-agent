-- New, independent facial-agent database only. Never run against the main business database.
CREATE SCHEMA facial_knowledge;
REVOKE ALL ON SCHEMA facial_knowledge FROM PUBLIC;

CREATE TABLE facial_knowledge.schema_migrations (
    version text PRIMARY KEY,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE facial_knowledge.releases (
    version text PRIMARY KEY CHECK (version ~ '^[A-Za-z0-9_.-]{1,80}$'),
    source_revision text NOT NULL,
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    purpose text NOT NULL CHECK (purpose = 'demo'),
    item_count integer NOT NULL CHECK (item_count = 20),
    published boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE facial_knowledge.module_plans (
    version text NOT NULL REFERENCES facial_knowledge.releases(version),
    module_key text NOT NULL,
    module text NOT NULL,
    plan_basic text NOT NULL,
    plan_exquisite text NOT NULL,
    plan_high text NOT NULL,
    PRIMARY KEY (version, module_key),
    UNIQUE (version, module)
);
CREATE TABLE facial_knowledge.items (
    version text NOT NULL REFERENCES facial_knowledge.releases(version),
    item_key text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 1 AND 20),
    module_key text NOT NULL,
    item_name text NOT NULL,
    current_status text NOT NULL,
    cause text NOT NULL,
    improve_method text NOT NULL,
    PRIMARY KEY (version, item_key),
    UNIQUE (version, ordinal),
    UNIQUE (version, item_name),
    FOREIGN KEY (version, module_key) REFERENCES facial_knowledge.module_plans(version,module_key)
);

CREATE FUNCTION facial_knowledge.protect_content() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    versions text[];
    release_row record;
BEGIN
    IF TG_OP='INSERT' THEN versions := ARRAY[NEW.version];
    ELSIF TG_OP='DELETE' THEN versions := ARRAY[OLD.version];
    ELSE versions := ARRAY[OLD.version, NEW.version]; END IF;
    -- Serialize content mutation with publication. Stable order also covers moving a draft row.
    FOR release_row IN SELECT published FROM facial_knowledge.releases
                      WHERE version = ANY(versions) ORDER BY version FOR UPDATE LOOP
        IF release_row.published THEN
            RAISE EXCEPTION 'Published demo knowledge is immutable';
        END IF;
    END LOOP;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_items BEFORE INSERT OR UPDATE OR DELETE ON facial_knowledge.items
    FOR EACH ROW EXECUTE FUNCTION facial_knowledge.protect_content();
CREATE TRIGGER immutable_plans BEFORE INSERT OR UPDATE OR DELETE ON facial_knowledge.module_plans
    FOR EACH ROW EXECUTE FUNCTION facial_knowledge.protect_content();

CREATE FUNCTION facial_knowledge.protect_release() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.published THEN RAISE EXCEPTION 'A release must be created unpublished'; END IF;
        RETURN NEW;
    END IF;
    IF OLD.published THEN RAISE EXCEPTION 'Published demo knowledge is immutable'; END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    IF NEW.published AND (
        (SELECT count(*) FROM facial_knowledge.items WHERE version=NEW.version) <> NEW.item_count
        OR (SELECT count(*) FROM facial_knowledge.module_plans WHERE version=NEW.version) <> 4
    ) THEN RAISE EXCEPTION 'Incomplete demo knowledge'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_release BEFORE INSERT OR UPDATE OR DELETE ON facial_knowledge.releases
    FOR EACH ROW EXECUTE FUNCTION facial_knowledge.protect_release();
CREATE FUNCTION facial_knowledge.reject_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Knowledge versions cannot be truncated';
END;
$$;
CREATE TRIGGER no_truncate_releases BEFORE TRUNCATE ON facial_knowledge.releases
    FOR EACH STATEMENT EXECUTE FUNCTION facial_knowledge.reject_truncate();
CREATE TRIGGER no_truncate_items BEFORE TRUNCATE ON facial_knowledge.items
    FOR EACH STATEMENT EXECUTE FUNCTION facial_knowledge.reject_truncate();
CREATE TRIGGER no_truncate_plans BEFORE TRUNCATE ON facial_knowledge.module_plans
    FOR EACH STATEMENT EXECUTE FUNCTION facial_knowledge.reject_truncate();
REVOKE ALL ON ALL TABLES IN SCHEMA facial_knowledge FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA facial_knowledge FROM PUBLIC;
