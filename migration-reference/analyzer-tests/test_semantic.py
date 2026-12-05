from copy import deepcopy
from dataclasses import asdict
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import numpy as np

from facial_agent.knowledge import KnowledgeIndex
from facial_agent.semantic import EmbeddingSettings, SemanticEmbedder, SemanticReviewer, request_embeddings
from facial_agent.vision import VisionSettings
from support import FixtureEmbedder, FixtureRepository, test_analyzer
from facial_agent import ConsultationAgent


def finding(title='眼下凹沟', location='下眼睑下方', observation='下眼睑下方可见沟状凹陷。', image_index=0):
    return {'title': title, 'location': location, 'observation': observation, 'image_index': image_index}


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.settings = EmbeddingSettings('embedding-secret', 'https://unit-test.invalid', 'test-embedding', dimension=3)

    def test_vectors_are_validated_reordered_and_normalized(self):
        response = {'output': {'embeddings': [
            {'index': 1, 'type': 'vl', 'embedding': [0, 4, 3]},
            {'index': 0, 'type': 'text', 'embedding': [3, 0, 4]}]}}
        with patch('facial_agent.semantic.request_embeddings', return_value=response):
            result = SemanticEmbedder(self.settings).encode(['甲', '乙'])
        np.testing.assert_allclose(result, [[.6, 0, .8], [0, .8, .6]])
        for records in ([{'index': 0, 'type': 'text', 'embedding': [0, 0, 0]}],
                        [{'index': 0, 'type': 'text', 'embedding': [float('nan'), 0, 1]}],
                        [{'index': 0, 'type': 'text', 'embedding': [1, 2]}],
                        [{'index': 2, 'type': 'text', 'embedding': [1, 0, 0]}]):
            with patch('facial_agent.semantic.request_embeddings', return_value={'output': {'embeddings': records}}), self.assertRaisesRegex(ValueError, '向量响应'):
                SemanticEmbedder(self.settings).encode(['甲'])

    def test_embedding_batches_obey_provider_limit(self):
        def respond(settings, texts):
            return {'output': {'embeddings': [{'index': i, 'type': 'text', 'embedding': [1, 0, 0]} for i in range(len(texts))]}}
        with patch('facial_agent.semantic.request_embeddings', side_effect=respond) as request:
            result = SemanticEmbedder(self.settings).encode(['测试'] * 21)
        self.assertEqual(result.shape, (21, 3))
        self.assertEqual([len(call.args[1]) for call in request.call_args_list], [20, 1])

    def test_embedding_errors_do_not_expose_secret_or_response(self):
        self.assertNotIn('embedding-secret', repr(self.settings))
        error = HTTPError(self.settings.base_url, 403, 'embedding-secret', {}, None)
        with patch('facial_agent.semantic.build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(ValueError, '^语义向量服务调用失败（HTTP 403）$'):
                request_embeddings(self.settings, ['测试'])

    def test_missing_permission_prevents_external_knowledge_request(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {}, clear=True), patch('facial_agent.semantic.request_embeddings') as request:
            with self.assertRaisesRegex(ValueError, 'REMOTE_KNOWLEDGE_ENABLED'):
                KnowledgeIndex(env_file=str(Path(directory) / 'missing.env'))
        request.assert_not_called()

    def make_index(self, target='kb-11', score=.95, relevant=True):
        embedder = FixtureEmbedder()
        original = embedder.encode
        def encode(texts):
            if texts and texts[0].startswith('项目：'):
                return original(texts)
            vectors = np.zeros((len(texts), 20), dtype=np.float32)
            vectors[:, 11] = .8
            vectors[:, 0] = .6
            return vectors
        embedder.encode = Mock(side_effect=encode)
        reviewer = Mock(model='fixture-review')
        def review(queries):
            return {query['query_id']: {item['item_id']: {
                'relevant': relevant if item['item_id'] == target else False,
                'review_score': score if item['item_id'] == target else .1,
                'reason': '测试：根据位置及观察语义评估'} for item in query['candidates']} for query in queries}
        reviewer.review.side_effect = review
        return KnowledgeIndex(reviewer=reviewer, repository=FixtureRepository(embedder))

    def test_different_name_is_adopted_by_semantics(self):
        index = self.make_index()
        trace = []
        result = index.retrieve([finding()], trace=trace)
        self.assertEqual(result[0]['item_name'], '泪沟的平整')
        self.assertNotEqual(result[0]['item_name'], trace[0]['query'])
        request = index.reviewer.review.call_args.args[0][0]
        self.assertEqual(request['problem']['location'], '下眼睑下方')
        self.assertEqual(request['problem']['observation'], finding()['observation'])
        self.assertEqual(len(request['candidates']), 5)
        self.assertEqual(sum(candidate['selected'] for candidate in trace[0]['candidates']), 1)

    def test_same_name_and_high_cosine_do_not_bypass_review(self):
        for relevant, score in [(False, .99), (True, .74)]:
            with self.subTest(relevant=relevant, score=score):
                index = self.make_index(relevant=relevant, score=score)
                trace = []
                result = index.retrieve([finding(title='泪沟的平整', location='额头', observation='额头色斑。')], trace=trace)
                self.assertEqual(result, [None])
                self.assertTrue(all(not candidate['selected'] for candidate in trace[0]['candidates']))

    def test_reviewer_can_choose_lower_vector_rank(self):
        index = self.make_index(target='kb-0')
        trace = []
        result = index.retrieve([finding()], trace=trace)
        self.assertEqual(result[0]['item_name'], '泪沟')
        selected = next(candidate for candidate in trace[0]['candidates'] if candidate['selected'])
        self.assertEqual(selected['rank'], 2)

    def test_identical_context_deduplicates_but_same_title_different_context_does_not(self):
        index = self.make_index()
        trace = []
        result = index.retrieve([finding(), finding(image_index=1), finding(location='额头', observation='可见褐色色斑。')], trace=trace)
        self.assertEqual(len(result), 3)
        self.assertEqual(len(trace), 2)
        self.assertEqual(trace[0]['finding_indices'], [0, 1])
        self.assertEqual(trace[0]['image_indices'], [0, 1])

    def test_empty_findings_skip_remote_queries(self):
        index = self.make_index()
        index.repository.embedder.encode.reset_mock()
        self.assertEqual(index.retrieve([]), [])
        index.repository.embedder.encode.assert_not_called()
        index.reviewer.review.assert_not_called()

    def test_reviewer_rejects_incomplete_foreign_or_invalid_results(self):
        reviewer = SemanticReviewer(VisionSettings('test-key', 'https://unit-test.invalid', 'test'))
        queries = [{'query_id': 0, 'problem': finding(), 'candidates': [{'item_id': 'kb-0'}]}]
        good = {'queries': [{'query_id': 0, 'candidates': [{'item_id': 'kb-0', 'score': .9, 'relevant': True, 'reason': '语义相关'}]}]}
        cases = []
        for field, value in [('item_id', 'kb-99'), ('score', True), ('score', 1.2), ('relevant', 'true')]:
            invalid = deepcopy(good); invalid['queries'][0]['candidates'][0][field] = value; cases.append(invalid)
        cases.append({'queries': []})
        for data in cases:
            response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data)}}]}
            with patch('facial_agent.semantic.request_completion', return_value=response), self.assertRaises(ValueError):
                reviewer.review(queries)
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(good)}}]}
        with patch('facial_agent.semantic.request_completion', return_value=response):
            self.assertEqual(reviewer.review(queries)[0]['kb-0']['review_score'], .9)

    def test_report_keeps_problem_title_and_displays_semantic_source(self):
        from io import BytesIO
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            index = self.make_index()
            agent = ConsultationAgent('missing.ttf', analyzer=test_analyzer(), knowledge_index=index)
            photo = BytesIO(); Image.new('RGB', (400, 400)).save(photo, 'PNG')
            item = {**finding(), 'region_id': 'tear_image_left', 'assessment': 'visible_issue'}
            content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '可观察', 'items': [item]}]})
            with patch('facial_agent.vision.request_completion', return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
                result = agent.analyze([photo.getvalue()])
            self.assertTrue(result.success, result.errors)
            self.assertIn('### 泪沟的平整（眼周—9C赋源星光眼）：', result.markdown)
            self.assertNotIn('语义匹配来源', result.markdown)
            self.assertEqual(result.knowledge_items[0]['observed_problem'], '眼下凹沟')
            self.assertIn('三套方案', result.markdown)
            self.assertNotIn('暂无对应知识', result.markdown)
