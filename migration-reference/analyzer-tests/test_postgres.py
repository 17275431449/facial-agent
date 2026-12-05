"""PostgreSQL regression restricted to a separately created disposable instance.

The owner DSN must be explicitly supplied. This suite must never use a retained
business database; it drops only the facial_knowledge schema in its test database.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import hashlib
import os
from pathlib import Path
import secrets
import socket
import tempfile
from threading import Barrier
import time
import unittest

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from facial_agent.knowledge_import import apply_migration, load_source_material, publish_release
from facial_agent.knowledge_store import KnowledgeUnavailable, PostgresKnowledgeRepository
from facial_agent.knowledge_types import content_digest


SERVICE_ROOT = Path(__file__).resolve().parents[1]
SOURCE = SERVICE_ROOT / 'import_materials/020b32c6/knowledge_data.py.source'
MIGRATION = SERVICE_ROOT / 'migrations/001_demo_knowledge.sql'
UPSTREAM_COMMIT = '020b32c64ed0f79c7a2fdd15449358624793146b'
# Independently calculated from the original upstream build_slices() before adaptation.
UPSTREAM_CONTENT_SHA256 = '1d49f49929e3515044d15a60bb5606f3d0793e6f836538f8d1425dc42c33ecad'
TEST_OWNER = 'facial_agent_test_owner'
TEST_READER = 'facial_agent_test_runtime'


class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.owner_dsn = os.environ.get('FACIAL_TEST_DATABASE_URL', '')
        if not cls.owner_dsn:
            raise unittest.SkipTest('FACIAL_TEST_DATABASE_URL requires an independent disposable PostgreSQL16 instance')
        settings = conninfo_to_dict(cls.owner_dsn)
        if (not settings.get('dbname', '').startswith('facial_agent_test_')
                or settings.get('user') != TEST_OWNER
                or settings.get('host') not in {'127.0.0.1', 'localhost', '::1'}):
            raise RuntimeError('Refusing non-isolated PostgreSQL test connection')
        with psycopg.connect(cls.owner_dsn, connect_timeout=5, autocommit=True) as conn:
            database, owner, version = conn.execute(
                'SELECT current_database(), current_user, current_setting(\'server_version_num\')'
            ).fetchone()
            if database != settings['dbname'] or owner != TEST_OWNER or int(version) // 10000 != 16:
                raise RuntimeError('Unexpected PostgreSQL test database identity or major version')
            if conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (TEST_READER,)).fetchone():
                raise RuntimeError('Test runtime role already exists; use a fresh disposable instance')
            password = secrets.token_urlsafe(32)
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}').format(
                sql.Identifier(TEST_READER), sql.Literal(password)))
        cls.reader_dsn = make_conninfo(cls.owner_dsn, user=TEST_READER, password=password)

    @classmethod
    def tearDownClass(cls):
        if not getattr(cls, 'reader_dsn', None):
            return
        with psycopg.connect(cls.owner_dsn, connect_timeout=5, autocommit=True) as conn:
            conn.execute('DROP SCHEMA IF EXISTS facial_knowledge CASCADE')
            conn.execute(sql.SQL('DROP OWNED BY {}').format(sql.Identifier(TEST_READER)))
            conn.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(TEST_READER)))

    def setUp(self):
        self.owner = psycopg.connect(self.owner_dsn, connect_timeout=5, autocommit=True)
        self.addCleanup(self.owner.close)
        self.owner.execute('DROP SCHEMA IF EXISTS facial_knowledge CASCADE')
        apply_migration(self.owner, MIGRATION)
        self.owner.execute(sql.SQL('GRANT USAGE ON SCHEMA facial_knowledge TO {}').format(sql.Identifier(TEST_READER)))
        self.owner.execute(sql.SQL('GRANT SELECT ON ALL TABLES IN SCHEMA facial_knowledge TO {}').format(sql.Identifier(TEST_READER)))
        self.version = 'upstream-020b32c6-demo-test'
        self.snapshot = load_source_material(SOURCE, self.version, normalize_missing_causes=False)
        self.reader = PostgresKnowledgeRepository(self.reader_dsn, self.version)

    def publish(self):
        return publish_release(self.owner, self.snapshot, source_revision=UPSTREAM_COMMIT)

    def create_complete_draft(self):
        with self.owner.transaction():
            self.owner.execute(
                'INSERT INTO facial_knowledge.releases '
                '(version,source_revision,source_sha256,content_sha256,purpose,item_count) VALUES(%s,%s,%s,%s,%s,%s)',
                (self.version, UPSTREAM_COMMIT, self.snapshot.source_sha256,
                 self.snapshot.content_sha256, 'demo', 20),
            )
            modules = {}
            for ordinal, item in enumerate(self.snapshot.items, 1):
                if item.module not in modules:
                    modules[item.module] = f'fixture-module-{len(modules) + 1}'
                    self.owner.execute(
                        'INSERT INTO facial_knowledge.module_plans '
                        '(version,module_key,module,plan_basic,plan_exquisite,plan_high) VALUES(%s,%s,%s,%s,%s,%s)',
                        (self.version, modules[item.module], item.module,
                         item.plan_basic, item.plan_exquisite, item.plan_high),
                    )
                self.owner.execute(
                    'INSERT INTO facial_knowledge.items '
                    '(version,item_key,ordinal,module_key,item_name,current_status,cause,improve_method) '
                    'VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                    (self.version, f'fixture-item-{ordinal}', ordinal, modules[item.module],
                     item.item_name, item.current_status, item.cause, item.improve_method),
                )

    def assert_waiting_for_lock(self, connection, future):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = self.owner.execute(
                'SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s', (connection.info.backend_pid,),
            ).fetchone()
            if row and row[0] == 'Lock':
                self.assertFalse(future.done())
                return
            if future.done():
                self.fail('Concurrent operation completed before the conflicting transaction committed')
            time.sleep(0.02)
        self.fail('Concurrent operation did not enter a database lock wait')

    def test_first_publication_preserves_all_fields_and_four_plan_modules(self):
        self.assertEqual(self.snapshot.content_sha256, UPSTREAM_CONTENT_SHA256)
        self.assertTrue(self.publish())
        loaded = self.reader.load_release()
        loaded.validate()
        self.reader.check_available(loaded)
        self.assertEqual(loaded.content_sha256, UPSTREAM_CONTENT_SHA256)
        self.assertEqual(loaded.source_sha256, hashlib.sha256(SOURCE.read_bytes()).hexdigest())
        self.assertEqual(loaded.purpose, 'demo')
        self.assertEqual(len(loaded.items), 20)
        # Compare each field without dumping business source text on assertion failure.
        for index, (before, after) in enumerate(zip(self.snapshot.items, loaded.items, strict=True)):
            for field, expected in asdict(before).items():
                with self.subTest(ordinal=index + 1, field=field):
                    actual = getattr(after, field)
                    self.assertEqual(hashlib.sha256(actual.encode()).hexdigest(),
                                     hashlib.sha256(expected.encode()).hexdigest())
        self.assertEqual(Counter(item.module for item in loaded.items), {
            '面部提升': 6, '眼周—9C赋源星光眼': 6,
            '口周—Vsmile口周年轻化': 4, '中轴线—光影骨相中轴线': 4,
        })
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.module_plans').fetchone()[0], 4)
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.items').fetchone()[0], 20)
        self.assertEqual(self.owner.execute(
            'SELECT count(*) FROM facial_knowledge.items i JOIN facial_knowledge.module_plans p '
            'ON (i.version,i.module_key)=(p.version,p.module_key)'
        ).fetchone()[0], 20)

    def test_same_version_is_idempotent_and_changed_content_cannot_overwrite(self):
        self.assertTrue(self.publish())
        self.assertFalse(self.publish())
        changed_item = replace(self.snapshot.items[0], cause=self.snapshot.items[0].cause + ' 测试改动')
        changed_items = (changed_item, *self.snapshot.items[1:])
        changed = replace(self.snapshot, items=changed_items, content_sha256=content_digest(changed_items))
        with self.assertRaises((ValueError, psycopg.Error)):
            publish_release(self.owner, changed, source_revision=UPSTREAM_COMMIT)
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.releases').fetchone()[0], 1)

    def test_two_connections_publish_the_same_version_once(self):
        barrier = Barrier(2)

        def publish_concurrently():
            with psycopg.connect(self.owner_dsn, connect_timeout=5, autocommit=True,
                                 options='-c statement_timeout=10000') as connection:
                barrier.wait(timeout=5)
                return publish_release(connection, self.snapshot, source_revision=UPSTREAM_COMMIT)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(publish_concurrently) for _ in range(2)]
            self.assertEqual(sorted(future.result(timeout=15) for future in futures), [False, True])
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.releases').fetchone()[0], 1)

    def test_initial_published_insert_is_rejected(self):
        with self.assertRaises(psycopg.Error):
            self.owner.execute(
                'INSERT INTO facial_knowledge.releases '
                '(version,source_revision,source_sha256,content_sha256,purpose,item_count,published) '
                'VALUES(%s,%s,%s,%s,%s,%s,true)',
                (self.version, UPSTREAM_COMMIT, self.snapshot.source_sha256,
                 self.snapshot.content_sha256, 'demo', 20),
            )
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.releases').fetchone()[0], 0)

    def test_content_write_waits_for_publication_then_is_rejected(self):
        self.create_complete_draft()
        with psycopg.connect(self.owner_dsn, connect_timeout=5,
                             options='-c statement_timeout=10000') as publisher, \
             psycopg.connect(self.owner_dsn, connect_timeout=5, autocommit=True,
                             options='-c statement_timeout=10000') as writer:
            publisher.execute('UPDATE facial_knowledge.releases SET published=true WHERE version=%s', (self.version,))
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    writer.execute, "UPDATE facial_knowledge.items SET cause='concurrent-change' WHERE ordinal=1",
                )
                try:
                    self.assert_waiting_for_lock(writer, future)
                finally:
                    publisher.commit()
                with self.assertRaises(psycopg.Error):
                    future.result(timeout=15)
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)

    def test_publication_waits_for_an_existing_draft_content_transaction(self):
        self.create_complete_draft()
        with psycopg.connect(self.owner_dsn, connect_timeout=5,
                             options='-c statement_timeout=10000') as writer, \
             psycopg.connect(self.owner_dsn, connect_timeout=5, autocommit=True,
                             options='-c statement_timeout=10000') as publisher:
            # An unchanged value keeps the expected content digest valid while exercising the write lock.
            writer.execute('UPDATE facial_knowledge.items SET cause=cause WHERE ordinal=1')
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    publisher.execute,
                    'UPDATE facial_knowledge.releases SET published=true WHERE version=%s', (self.version,),
                )
                try:
                    self.assert_waiting_for_lock(publisher, future)
                finally:
                    writer.commit()
                self.assertEqual(future.result(timeout=15).rowcount, 1)
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)

    def test_invalid_source_hash_is_rejected_without_publication(self):
        invalid = replace(self.snapshot, source_sha256='0' * 64)
        with self.assertRaises((ValueError, psycopg.Error)):
            publish_release(self.owner, invalid, source_revision=UPSTREAM_COMMIT)
        self.assertEqual(self.owner.execute('SELECT count(*) FROM facial_knowledge.releases').fetchone()[0], 0)

    def test_migration_replay_preserves_checksum_and_published_content(self):
        self.publish()
        self.assertFalse(apply_migration(self.owner, MIGRATION))
        with tempfile.TemporaryDirectory() as temporary:
            changed = Path(temporary) / MIGRATION.name
            changed.write_bytes(MIGRATION.read_bytes() + b'\n-- changed test checksum\n')
            with self.assertRaises(ValueError):
                apply_migration(self.owner, changed)
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)

    def test_import_refuses_a_database_without_the_dedicated_prefix(self):
        # This is the same disposable server's empty default database, never a business instance.
        with psycopg.connect(make_conninfo(self.owner_dsn, dbname='postgres'),
                              connect_timeout=5, autocommit=True) as other:
            with self.assertRaises(ValueError):
                apply_migration(other, MIGRATION)
            with self.assertRaises(ValueError):
                publish_release(other, self.snapshot, source_revision=UPSTREAM_COMMIT)
            self.assertIsNone(other.execute("SELECT to_regclass('facial_knowledge.releases')").fetchone()[0])

    def test_runtime_role_cannot_write_and_repository_transactions_are_read_only(self):
        self.publish()
        with psycopg.connect(self.reader_dsn, connect_timeout=5, autocommit=True) as conn:
            for statement in (
                "UPDATE facial_knowledge.items SET cause='unauthorized'",
                'DELETE FROM facial_knowledge.items',
                'TRUNCATE facial_knowledge.items',
                "CREATE TABLE facial_knowledge.unauthorized(value text)",
            ):
                with self.subTest(operation=statement.split()[0]), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
        with self.reader._connect() as conn:
            self.assertEqual(conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'], 'on')
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)

    def test_published_content_rejects_owner_changes_deletes_and_truncation(self):
        self.publish()
        statements = (
            "UPDATE facial_knowledge.items SET cause='owner-change'",
            'DELETE FROM facial_knowledge.items',
            "UPDATE facial_knowledge.module_plans SET plan_basic='owner-change'",
            'DELETE FROM facial_knowledge.module_plans',
            "UPDATE facial_knowledge.releases SET content_sha256=repeat('0',64)",
            'DELETE FROM facial_knowledge.releases',
            'TRUNCATE facial_knowledge.items',
            'TRUNCATE facial_knowledge.module_plans CASCADE',
            'TRUNCATE facial_knowledge.releases CASCADE',
        )
        for index, statement in enumerate(statements):
            with self.subTest(operation=index), self.assertRaises(psycopg.Error):
                self.owner.execute(statement)
        self.assertEqual(self.reader.load_release().content_sha256, UPSTREAM_CONTENT_SHA256)

    def test_missing_version_never_falls_back_to_packaged_business_content(self):
        self.publish()
        missing = PostgresKnowledgeRepository(self.reader_dsn, 'missing-demo-version')
        with self.assertRaises(KnowledgeUnavailable):
            missing.load_release()
        with self.assertRaises(KnowledgeUnavailable):
            missing.check_available(self.snapshot)

    def test_database_connection_failure_never_uses_stale_memory_or_files(self):
        self.publish()
        with socket.socket() as reserved:
            reserved.bind(('127.0.0.1', 0))
            offline = PostgresKnowledgeRepository(make_conninfo(
                self.reader_dsn, host='127.0.0.1', port=str(reserved.getsockname()[1])
            ), self.version)
            for operation in (offline.load_release, lambda: offline.check_available(self.snapshot)):
                with self.assertRaises(KnowledgeUnavailable):
                    operation()

    def test_privileged_missing_row_is_detected_without_fallback(self):
        self.publish()
        # Deliberate corruption is limited to this disposable instance.
        self.owner.execute('ALTER TABLE facial_knowledge.items DISABLE TRIGGER USER')
        self.owner.execute('DELETE FROM facial_knowledge.items WHERE ordinal=1')
        self.owner.execute('ALTER TABLE facial_knowledge.items ENABLE TRIGGER USER')
        with self.assertRaises(KnowledgeUnavailable):
            self.reader.load_release()

    def test_privileged_field_tampering_is_detected_without_fallback(self):
        self.publish()
        self.owner.execute('ALTER TABLE facial_knowledge.items DISABLE TRIGGER USER')
        self.owner.execute("UPDATE facial_knowledge.items SET cause='corrupted' WHERE ordinal=1")
        self.owner.execute('ALTER TABLE facial_knowledge.items ENABLE TRIGGER USER')
        with self.assertRaises(KnowledgeUnavailable):
            self.reader.load_release()

    def test_replaced_release_hash_invalidates_loaded_snapshot(self):
        self.publish()
        self.owner.execute('ALTER TABLE facial_knowledge.releases DISABLE TRIGGER USER')
        self.owner.execute("UPDATE facial_knowledge.releases SET content_sha256=repeat('0',64)")
        self.owner.execute('ALTER TABLE facial_knowledge.releases ENABLE TRIGGER USER')
        with self.assertRaises(KnowledgeUnavailable):
            self.reader.check_available(self.snapshot)
        with self.assertRaises(KnowledgeUnavailable):
            self.reader.load_release()


if __name__ == '__main__':
    unittest.main()
