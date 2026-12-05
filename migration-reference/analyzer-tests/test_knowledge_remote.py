from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
from threading import Barrier
import unittest
from unittest.mock import Mock,patch

from facial_agent.knowledge import KnowledgeIndex
from facial_agent.knowledge_store import RemoteKnowledgeRepository,KnowledgeUnavailable,bind_knowledge_scope
from support import FixtureRepository,FixtureReviewer


def scope(index='ridx_facial_one',tenant='tenant-one'):
    return dict(tenant_id=tenant,index_id=index,binding_version=1,knowledge_domain='facial_analysis',knowledge_purpose='demo',
        manifest_sha256='a'*64,embedding_model='fixture-model',revoked_item_ids=[],now='2026-11-09T12:00:00Z')


def response(index='ridx_facial_one'):
    snapshot=FixtureRepository().load_release()
    return dict(index_id=index,version=index,source_sha256=snapshot.source_sha256,
        knowledge_domain='facial_analysis',content_sha256=snapshot.content_sha256,knowledge_purpose='demo',items=[asdict(item) for item in snapshot.items])


class RemoteKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.client=RemoteKnowledgeRepository('http://127.0.0.1:4192/internal/v1/retrieval/facial','facial_unit_b91d5342f9ce870a2d42e13c')

    def test_startup_validates_config_without_embedding_or_fetching_content(self):
        with patch('facial_agent.knowledge.RemoteKnowledgeRepository.from_env',return_value=self.client),patch.object(RemoteKnowledgeRepository,'_request') as request:
            index=KnowledgeIndex(reviewer=FixtureReviewer())
            index.check_ready()
            request.assert_not_called()
        with self.assertRaises(KnowledgeUnavailable):index.ensure_available()
        self.assertFalse(hasattr(index,'embedder'))
        self.assertFalse(hasattr(index,'index'))

    def test_request_cache_is_scoped_and_discarded_at_exit(self):
        barrier=Barrier(2)
        def run(index,tenant):
            with bind_knowledge_scope(scope(index,tenant)):
                first=self.client.load_release()
                barrier.wait(timeout=5)
                second=self.client.load_release()
                self.assertIs(first,second)
                return first.version
        def reply(client,operation,queries=None):
            from facial_agent.knowledge_store import _request_state
            return response(_request_state()['scope']['index_id'])
        with patch.object(RemoteKnowledgeRepository,'_request',reply),ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(run,'ridx_facial_one','tenant-one'),pool.submit(run,'ridx_facial_two','tenant-two')]
            self.assertEqual([future.result() for future in futures],['ridx_facial_one','ridx_facial_two'])
        with self.assertRaises(KnowledgeUnavailable):self.client.load_release()

    def test_hash_failure_missing_scope_and_db_failure_have_no_fallback(self):
        malformed=response();malformed['items'][0]['cause']='tampered'
        with bind_knowledge_scope(scope()),patch.object(RemoteKnowledgeRepository,'_request',return_value=malformed):
            with self.assertRaises(KnowledgeUnavailable):self.client.load_release()
        with bind_knowledge_scope(scope()),patch.object(RemoteKnowledgeRepository,'_request',side_effect=KnowledgeUnavailable('offline')):
            with self.assertRaises(KnowledgeUnavailable):self.client.load_release()

    def test_candidate_duplicate_foreign_ordinal_and_invalid_score_rejected(self):
        snapshot=FixtureRepository().load_release()
        for matches in ([dict(ordinal=0,score=.9),dict(ordinal=0,score=.8)],
                        [dict(ordinal=20,score=.9)],[dict(ordinal=1,score=float('nan'))]):
            result=dict(index_id='ridx_facial_one',content_sha256=snapshot.content_sha256,results=[matches])
            with self.subTest(matches=matches),bind_knowledge_scope(scope()),patch.object(RemoteKnowledgeRepository,'_request',return_value=result):
                with self.assertRaises(KnowledgeUnavailable):self.client.recall(['observation'],snapshot)

    def test_body_signature_bound_to_current_tenant_and_no_proxy_or_redirect(self):
        value=response()
        connection=Mock()
        connection.__enter__=Mock(return_value=connection)
        connection.__exit__=Mock(return_value=False)
        connection.read.return_value=json.dumps(value).encode()
        with bind_knowledge_scope(scope()),patch('facial_agent.knowledge_store.build_opener') as opener:
            opener.return_value.open.return_value=connection
            self.client.load_release()
            request=opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)['scope']['tenant_id'],'tenant-one')
            self.assertNotIn(self.client.secret,request.data.decode())
            self.assertTrue(request.get_header('Authorization').startswith('Bearer '))
            self.assertEqual(opener.call_args.args[0].proxies,{})
        self.assertNotIn(self.client.secret,repr(self.client))

    def test_cross_domain_scope_and_response_are_rejected(self):
        for domain in ('main_chat', None):
            bad = scope()
            if domain is None:
                del bad['knowledge_domain']
            else:
                bad['knowledge_domain'] = domain
            with self.assertRaises(KnowledgeUnavailable), bind_knowledge_scope(bad):
                self.fail('cross-domain scope admitted')
            value = response()
            if domain is None:
                del value['knowledge_domain']
            else:
                value['knowledge_domain'] = domain
            connection = Mock()
            connection.__enter__ = Mock(return_value=connection)
            connection.__exit__ = Mock(return_value=False)
            connection.read.return_value = json.dumps(value).encode()
            with bind_knowledge_scope(scope()), patch('facial_agent.knowledge_store.build_opener') as opener:
                opener.return_value.open.return_value = connection
                with self.assertRaises(KnowledgeUnavailable):
                    self.client.load_release()

    def test_all_revoked_candidates_do_not_call_reviewer_or_invent_knowledge(self):
        repository=FixtureRepository()
        repository.recall=Mock(return_value=[[]])
        reviewer=Mock(model='fixture-review')
        index=KnowledgeIndex(repository=repository,reviewer=reviewer)
        self.assertEqual(index.retrieve([dict(title='observed',location='location',observation='observation',image_index=0)]),[None])
        reviewer.review.assert_not_called()
