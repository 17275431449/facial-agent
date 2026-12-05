from contextlib import nullcontext
import hashlib
import unittest
from unittest.mock import Mock, patch

from facial_agent.knowledge_import import bind_shared_index, enqueue_shared_build, shared_build_inputs
from support import FixtureRepository


class ImportDomainTests(unittest.TestCase):
    def connection(self, execute):
        conn = Mock()
        conn.transaction.side_effect = nullcontext
        conn.execute.side_effect = execute
        return conn

    def test_import_uses_independent_identity_and_explicit_facial_domain(self):
        snapshot = FixtureRepository().load_release()
        rows = shared_build_inputs(snapshot)
        inserts = []

        def execute(sql, params=None):
            if sql.startswith('SELECT build_id,'):
                self.assertTrue(params[0].startswith('rbld_facial_'))
                return Mock(fetchone=lambda: None)
            if sql.startswith('INSERT INTO rag.index_build_requests'):
                self.assertIn('knowledge_domain', sql)
                self.assertIn("'facial_analysis'", sql)
                self.assertTrue(params[2].startswith('kpub_facial_'))
                self.assertEqual(params[3], 'internal_test')
            if sql.startswith('INSERT INTO rag.index_build_inputs'):
                inserts.append(params)
            if sql.startswith('SELECT body_sha256,metadata'):
                return Mock(fetchall=lambda: [(row['body_sha256'], row['metadata']) for row in rows])
            return Mock()

        with patch('facial_agent.knowledge_import._shared_scope'):
            result = enqueue_shared_build(self.connection(execute), snapshot,
                                          institution_id='fixture-clinic', requested_by='test-importer')
        self.assertTrue(result['created'])
        self.assertEqual(len(inserts), 20)

    def test_import_collision_in_main_domain_rejected_before_input_read(self):
        snapshot = FixtureRepository().load_release()
        rows = shared_build_inputs(snapshot)
        digest = hashlib.sha256(''.join(row['body_sha256'] for row in rows).encode()).hexdigest()

        def execute(sql, params=None):
            if sql.startswith('SELECT build_id,'):
                return Mock(fetchone=lambda: (params[0], digest, 20, 'internal_test', 'main_chat'))
            if 'rag.index_build_inputs' in sql or sql.startswith('INSERT'):
                self.fail('cross-domain collision reached input read or write')
            return Mock()

        with patch('facial_agent.knowledge_import._shared_scope'), self.assertRaisesRegex(ValueError, '知识域'):
            enqueue_shared_build(self.connection(execute), snapshot,
                                 institution_id='fixture-clinic', requested_by='test-importer')

    def test_binding_rejects_main_or_mixed_domains_before_reading_metadata(self):
        for index_domain, build_domain in [('main_chat', 'main_chat'), ('facial_analysis', 'main_chat'),
                                           ('main_chat', 'facial_analysis'), (None, 'facial_analysis')]:
            def execute(sql, params=None):
                if sql.startswith('SELECT i.build_id'):
                    return Mock(fetchone=lambda: ('build', 'internal_test', 'ready', 20, 'ready',
                                                  'index', index_domain, build_domain))
                if 'rag.index_build_inputs' in sql or sql.startswith('INSERT'):
                    self.fail('cross-domain binding reached input read or write')
                return Mock()

            with self.subTest(index=index_domain, build=build_domain), patch('facial_agent.knowledge_import._shared_scope'), self.assertRaises(ValueError):
                bind_shared_index(self.connection(execute), institution_id='fixture-clinic', index_id='index',
                                  expected_revision=0, requested_by='test-importer', allow_demo=True)

    def test_facial_binding_only_updates_its_own_publication_head(self):
        metadata = [row['metadata'] for row in shared_build_inputs(FixtureRepository().load_release())]
        writes = []

        def execute(sql, params=None):
            if sql.startswith('SELECT i.build_id'):
                return Mock(fetchone=lambda: ('build', 'internal_test', 'ready', 20, 'ready',
                                              'index', 'facial_analysis', 'facial_analysis'))
            if sql.startswith('SELECT metadata'):
                return Mock(fetchall=lambda: [(row,) for row in metadata])
            if sql.startswith('SELECT revision'):
                return Mock(fetchone=lambda: None)
            if sql.startswith(('INSERT', 'UPDATE', 'DELETE')):
                writes.append(sql)
            return Mock()

        with patch('facial_agent.knowledge_import._shared_scope'):
            revision = bind_shared_index(self.connection(execute), institution_id='fixture-clinic', index_id='index',
                                         expected_revision=0, requested_by='test-importer', allow_demo=True)
        self.assertEqual(revision, 1)
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0].startswith('INSERT INTO face_analysis_knowledge_bindings'))


if __name__ == '__main__':
    unittest.main()
