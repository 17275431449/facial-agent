"""主Agent接口契约、逐图隔离与容量限制的离线回归。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image
from facial_agent import ConsultationAgent
from facial_agent.api import create_app
from facial_agent.media import publish_artifact
from media_support import SECRET, FixtureReader, FixtureArtifacts, envelope, photo, signed
from facial_agent.landmarks import FaceGeometry
from facial_agent.knowledge_types import DEMO_NOTICE
from facial_agent.knowledge_store import KnowledgeUnavailable
from facial_agent.states import ModelResponseError, UpstreamServiceError
from support import test_analyzer, test_index, completion_for_payload
from support import fixture_slices as build_slices


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.agent = ConsultationAgent('/missing.ttf',
                                       analyzer=test_analyzer(), knowledge_index=test_index())
        buffer = BytesIO()
        Image.new('RGB', (400, 400), 'gray').save(buffer, 'PNG')
        self.photo = buffer.getvalue()
        self.reader, self.artifacts = FixtureReader(self.photo), FixtureArtifacts()
        self.agent.analyzer.artifact_publisher = publish_artifact
        self.app = create_app(agent=self.agent, reader=self.reader, artifact_client=self.artifacts, service_secret=SECRET, env_file='/dev/null')
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = {}
        self.payload = envelope([photo(self.photo)])
        mock = patch('facial_agent.vision.request_completion', side_effect=completion_for_payload)
        mock.start()
        self.addCleanup(mock.stop)

    def post(self, payload=None):
        payload = self.payload if payload is None else ({**self.payload, **payload} if isinstance(payload, dict) else payload)
        return self.client.post('/internal/v2/analyze', **signed(payload))

    def test_environment_projects_scope_to_default_reader_and_artifacts(self):
        host = 'synthetic.oss-cn-shanghai.aliyuncs.com'
        values = {'HUAMEI_MEDIA_ALLOWED_HOSTS': host, 'HUAMEI_MEDIA_OSS_HOST': host, 'HUAMEI_MEDIA_OSS_PREFIX': 'dev',
                  'FACIAL_ARTIFACT_ENDPOINT': 'http://runtime:4200/internal/v1/facial-artifacts'}
        with patch.dict('os.environ', values), patch('facial_agent.api.ImageReader') as reader:
            with TestClient(create_app(agent=self.agent, service_secret=SECRET, env_file='/dev/null')) as client:
                scope = reader.call_args.kwargs['oss_scope']
                self.assertEqual((scope.host, scope.prefix), (host, 'dev'))
                self.assertEqual(client.app.state.artifacts.oss_scope, scope)
        for host_value, prefix in ((host, ''), ('', 'dev'), ('', ''), ('media.test', 'dev'), (host, 'dev/../gray')):
            with self.subTest(host=host_value, prefix=prefix), patch.dict('os.environ', {
                    **values, 'HUAMEI_MEDIA_OSS_HOST':host_value, 'HUAMEI_MEDIA_OSS_PREFIX':prefix,
            }), self.assertRaisesRegex(ValueError, 'MEDIA_OSS_SCOPE_INVALID'):
                create_app(agent=self.agent, service_secret=SECRET, env_file='/dev/null')

    def test_api_requires_token_and_never_echoes_invalid_body(self):
        response = self.client.post('/internal/v2/analyze', content='PRIVATE-FACE-BYTES')
        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.json()['state_code'], 7)
        self.assertNotIn('PRIVATE', response.text)
        self.assertEqual(self.client.get('/health/live').status_code, 200)
        self.assertEqual(self.client.get('/health/ready').status_code, 200)
        self.assertEqual(self.client.get('/health/ready', headers=self.headers).json()['max_images'], 3)

    def test_signed_scope_tampering_and_expiry_fail_before_io(self):
        from datetime import datetime, timedelta, timezone
        call = signed(self.payload)
        altered = {**self.payload, 'institution_id': 'another-hospital'}
        response = self.client.post('/internal/v2/analyze', content=json.dumps(altered).encode(), headers=call['headers'])
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.reader.calls, [])
        expired = {**self.payload, 'expires_at': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
        self.assertEqual(self.post(expired).status_code, 400)
        self.assertEqual(self.reader.calls, [])
        mismatched = {**self.payload, 'knowledge_ref': {**self.payload['knowledge_ref'], 'tenant_id': 'other-hospital'}}
        self.assertEqual(self.post(mismatched).status_code, 400)
        self.assertEqual(self.reader.calls, [])

    def test_signed_main_chat_or_missing_knowledge_domain_is_rejected_before_io(self):
        for domain in ('main_chat', None):
            ref = {**self.payload['knowledge_ref'], 'knowledge_domain': domain}
            if domain is None:
                del ref['knowledge_domain']
            self.assertEqual(self.post({'knowledge_ref': ref}).status_code, 400)
        self.assertEqual(self.reader.calls, [])

    def test_online_base64_input_and_webp_are_rejected(self):
        for item in ({'photo_id': 'front', 'base64': 'PRIVATE-BASE64'},
                     {**self.payload['photos'][0], 'mime_type': 'image/webp'}):
            response = self.post({'photos': [item]})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn('PRIVATE', response.text)
        self.assertEqual(self.reader.calls, [])

    def test_expired_authorization_after_model_never_uploads_or_delivers_result(self):
        with patch('facial_agent.integration.remaining_seconds', side_effect=UpstreamServiceError('FACIAL_EXECUTION_EXPIRED')):
            result = self.post().json()
        self.assertEqual(result['state_code'], 9)
        self.assertIsNone(result['images'][0]['image'])
        self.assertTrue(all(purpose == 'model-input' for _, purpose, _ in self.artifacts.uploads))

    def test_image_limits_and_unique_identifiers(self):
        for count in (0, 4):
            body = {'photos': [photo(self.photo, f'p-{i}') for i in range(count)]}
            response = self.post(body)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()['state_code'], 7)
        body = {'photos': self.payload['photos'] * 2}
        self.assertEqual(self.post(body).json()['state_code'], 7)
        response = self.post({'photos': [photo(self.photo, f'p-{i}') for i in range(3)]})
        self.assertEqual(len(response.json()['images']), 3)
        self.assertEqual(response.json()['state_code'], 1)

    def test_mixed_invalid_upload_and_success_keep_order_and_report_numbers(self):
        body = {'photos': [
            photo(b'invalid', 'bad'), photo(self.photo, 'good')]}
        response = self.post(body)
        result = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result['state_code'], 1)
        self.assertTrue(result['partial_success'])
        self.assertEqual(result['state_codes'], [7, 1])
        self.assertEqual([item['photo_id'] for item in result['images']], ['bad', 'good'])
        self.assertIsNone(result['images'][0]['image'])
        self.assertEqual(result['images'][0]['photo_condition']['code'], 'invalid_file')
        self.assertEqual(result['images'][0]['photo_condition']['label'], '图片文件不符合要求')
        self.assertEqual(result['images'][0]['knowledge_items'], [])
        self.assertEqual(result['images'][1]['photo_condition']['code'], 'observable')
        self.assertIn('图片2', result['images'][1]['report'])
        self.assertNotIn('图片1', result['images'][1]['report'])
        self.assertNotIn('debug', result)

    def test_local_and_model_states_and_empty_findings(self):
        for status, code, condition in [('unclear', 2, 'unreliable_location'), ('no_face', 3, 'no_reliable_face'),
                                        ('multiple_faces', 4, 'multiple_faces')]:
            with patch.object(self.agent.analyzer.locator, 'locate', return_value=FaceGeometry((400, 400), status, '照片不可观察')):
                result = self.post().json()
            self.assertEqual(result['state_code'], code)
            self.assertEqual(result['images'][0]['image']['kind'], 'original')
            self.assertEqual(result['images'][0]['photo_condition']['code'], condition)
            self.assertEqual(result['images'][0]['knowledge_items'], [])
        for status, code, condition in [('unclear', 5, 'model_unobservable'), ('no_face', 5, 'model_unobservable'),
                ('multiple_faces', 5, 'model_unobservable'), ('usable', 6, 'observable'),
                ('partially_observable', 6, 'partially_observable')]:
            content = json.dumps({'images': [{'image_index': 0, 'status': status, 'note': '模型观察说明', 'items': []}]})
            with patch('facial_agent.vision.request_completion', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
                result = self.post().json()
            self.assertEqual(result['state_code'], code)
            self.assertEqual(result['images'][0]['photo_condition']['code'], condition)
            self.assertEqual(result['images'][0]['photo_condition']['note'], '模型观察说明')
            self.assertEqual(result['images'][0]['knowledge_items'], [])

    def test_one_model_failure_does_not_discard_other_images(self):
        original = self.agent.analyze
        # 用独立的返回值避免共享patch改变并发执行中的其他图片。
        with patch('facial_agent.main.visual_analyze_tool', side_effect=ModelResponseError('格式无效')):
            failed = self.agent.analyze([self.photo])
        def independent(data, **kwargs):
            return failed if kwargs['image_numbers'] == [1] else original(data, **kwargs)
        with patch.object(self.agent, 'analyze', side_effect=independent):
            result = self.post({'photos': [self.payload['photos'][0], photo(self.photo, 'side')]}).json()
        self.assertEqual([item['state_code'] for item in result['images']], [8, 1])
        self.assertTrue(result['partial_success'])

    def test_service_failure_and_unready_state(self):
        with patch('facial_agent.vision.request_completion', side_effect=UpstreamServiceError('private-service-detail')):
            response = self.post()
        self.assertEqual(response.json()['state_code'], 9)
        self.assertIsNone(response.json()['images'][0]['photo_condition'])
        self.assertNotIn('private-service-detail', response.text)
        self.agent.startup_error = 'private-config-detail'
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.post().json()['state_code'], 10)
        self.assertEqual(self.client.get('/health/ready', headers=self.headers).status_code, 503)

    def test_no_contour_and_render_failure_never_claim_annotated(self):
        result = self.post().json()['images'][0]
        self.assertEqual(result['state_code'], 1)
        self.assertEqual(result['annotation_status'], 'failed')
        self.assertEqual(result['image']['kind'], 'original')
        self.assertEqual(self.artifacts.files[result['image']['image_url']], self.photo)
        self.assertEqual(result['annotated_count'], 0)
        with patch('facial_agent.main.facial_mark_render', return_value=b'marked-jpeg'):
            result = self.post().json()['images'][0]
        self.assertEqual(result['annotation_status'], 'complete')
        self.assertEqual(result['image']['kind'], 'annotated')
        self.assertEqual(result['image']['mime_type'], 'image/jpeg')

    def test_unknown_issue_remains_success_with_original_and_warning(self):
        content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '可观察', 'items': [
            {'region_id': None, 'title': '鼻翼黑头', 'location': '鼻翼', 'assessment': 'visible_issue', 'observation': '鼻翼可见黑色点状毛孔。'}]}]})
        with patch('facial_agent.vision.request_completion', return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
            result = self.post().json()['images'][0]
        self.assertEqual(result['state_code'], 1)
        self.assertEqual(result['annotation_status'], 'unavailable')
        self.assertEqual(result['knowledge_status'], 'unmatched')
        self.assertEqual(result['image']['kind'], 'original')
        self.assertIn('暂无对应知识', result['report'])
        self.assertEqual(result['knowledge_items'], [])
        self.assertEqual(result['unmatched_findings'][0]['observed_problem'], '鼻翼黑头')

    def test_knowledge_uses_selected_source_and_real_observation(self):
        def response(settings, payload):
            output = completion_for_payload(settings, payload)
            data = json.loads(output['choices'][0]['message']['content'])
            data['images'][0]['items'][0]['title'] = '眼下凹沟'
            output['choices'][0]['message']['content'] = json.dumps(data)
            return output
        with patch('facial_agent.vision.request_completion', side_effect=response):
            result = self.post().json()['images'][0]
        item = result['knowledge_items'][0]
        source = build_slices()[0]
        self.assertEqual(item['item_name'], source.item_name)
        self.assertEqual(item['observed_problem'], '眼下凹沟')
        self.assertEqual(item['current_status'], '下眼睑下方可见沟状凹陷。')
        self.assertNotEqual(item['current_status'], source.current_status)
        self.assertEqual(item['cause'], source.cause)
        self.assertEqual(item['improve_method'], source.improve_method)
        self.assertEqual(item['plans'], {'basic': source.plan_basic, 'exquisite': source.plan_exquisite, 'high': source.plan_high})
        self.assertEqual(result['knowledge_status'], 'matched')
        self.assertIn('### 泪沟（面部提升）：', result['report'])
        self.assertNotIn('语义匹配来源', result['report'])

    def test_demo_notice_is_preserved_in_individual_and_aggregate_reports(self):
        with patch('facial_agent.vision.request_completion', side_effect=completion_for_payload):
            result = self.post().json()
        self.assertIn(DEMO_NOTICE, result['report'])
        self.assertIn(DEMO_NOTICE, result['images'][0]['report'])

    def test_postgres_failure_still_blocks_readiness_and_structured_delivery(self):
        repository = self.agent.index.repository
        with patch.object(repository, 'check_available', side_effect=KnowledgeUnavailable('private-db-detail')):
            response = self.client.get('/health/ready')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private-db-detail', response.text)
        self.assertEqual(self.client.get('/health/ready').json()['api_version'], '2.0.0')
        with (patch.object(repository, 'check_available', side_effect=[None, KnowledgeUnavailable('private-db-detail')]),
              patch('facial_agent.vision.request_completion', side_effect=completion_for_payload)):
            result = self.post().json()
        self.assertEqual(result['state_code'], 9)
        image = result['images'][0]
        self.assertEqual(image['photo_condition']['code'], 'observable')
        self.assertEqual(image['knowledge_items'], [])
        self.assertEqual(image['unmatched_findings'], [])
        self.assertIsNone(image['image'])
        self.assertNotIn('三套方案', result['report'])
        self.assertNotIn('private-db-detail', json.dumps(result))

    def test_partial_photos_group_same_knowledge_across_sides_and_images(self):
        items = [
            {'region_id': 'tear_image_left', 'title': '眼下凹沟', 'location': '画面左侧眼下',
             'assessment': 'visible_issue', 'observation': '左侧下眼睑下方可见沟状凹陷。'},
            {'region_id': 'tear_image_right', 'title': '下眼睑凹陷', 'location': '画面右侧眼下',
             'assessment': 'visible_issue', 'observation': '右侧下眼睑下方可见沟状凹陷。'},
            {'region_id': None, 'title': '鼻翼黑头', 'location': '鼻翼',
             'assessment': 'visible_issue', 'observation': '鼻翼可见黑色点状毛孔。'},
        ]
        content = json.dumps({'images': [{'image_index': 0, 'status': 'partially_observable',
                                         'note': '额头被头发遮挡，仅分析其他可见部位', 'items': items}]})
        with patch('facial_agent.vision.request_completion', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
            result = self.post({'photos': [self.payload['photos'][0], photo(self.photo, 'side')]}).json()
        self.assertEqual(result['state_code'], 1)
        self.assertFalse(result['partial_success'])
        for image in result['images']:
            self.assertEqual(image['photo_condition']['code'], 'partially_observable')
            self.assertEqual(image['photo_condition']['label'], '局部可观察')
            self.assertEqual(image['finding_count'], 3)
            self.assertEqual(image['knowledge_status'], 'partial')
            self.assertEqual(len(image['knowledge_items']), 2)
            self.assertEqual(len(image['unmatched_findings']), 1)
        report = result['report']
        self.assertEqual(report.count('### 泪沟（面部提升）：'), 1)
        self.assertEqual(report.count('### 三套方案'), 1)
        for number in (1, 2):
            for side in ('左', '右'):
                self.assertIn(f'图片{number}（画面{side}侧眼下）', report)
        self.assertIn('鼻翼黑头', report)
        self.assertNotIn('语义匹配来源', report)

    def test_retrieval_failure_keeps_photo_judgment_but_visual_failure_does_not(self):
        for error, code in [(ModelResponseError('private-format'), 8), (UpstreamServiceError('private-service'), 9)]:
            with self.subTest(stage='retrieval', code=code), patch.object(self.agent.index, 'retrieve', side_effect=error):
                result = self.post().json()['images'][0]
                self.assertEqual(result['state_code'], code)
                self.assertEqual(result['photo_condition']['code'], 'observable')
                self.assertEqual(result['knowledge_items'], [])
                self.assertNotIn('private', json.dumps(result))
            with self.subTest(stage='vision', code=code), patch('facial_agent.vision.request_completion', side_effect=error):
                result = self.post().json()['images'][0]
                self.assertEqual(result['state_code'], code)
                self.assertIsNone(result['photo_condition'])
                self.assertEqual(result['knowledge_items'], [])

    def test_total_size_is_checked_before_any_model_call(self):
        with patch('facial_agent.integration.MAX_TOTAL_BYTES', 1), patch('facial_agent.vision.request_completion') as model:
            response = self.post()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['state_code'], 7)
        model.assert_not_called()

    def test_invalid_input_envelope_and_data_url(self):
        cases = [{'photos': []}, {**self.payload, 'age': True}, {**self.payload, 'unexpected': 'PRIVATE'}]
        for payload in cases:
            response = self.post(payload)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()['state_code'], 7)
            self.assertNotIn('PRIVATE', response.text)
        body = {'photos': [{**photo(self.photo), 'image_url': 'data:image/png;base64,PRIVATE'}]}
        self.assertEqual(self.post(body).status_code, 400)

    def test_body_size_content_type_and_json_errors(self):
        for headers, content, status in [({'Content-Type': 'text/plain'}, '{}', 415),
                ({'Content-Type': 'application/json'}, '{bad-json', 401),
                ({'Content-Type': 'application/json', 'Content-Length': str(30 * 1024 * 1024)}, '{}', 413)]:
            response = self.client.post('/internal/v2/analyze', content=content, headers={**self.headers, **headers})
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json()['state_code'], None if status == 401 else 7)
        with patch('facial_agent.api.MAX_BODY_BYTES', 10):
            response = self.client.post('/internal/v2/analyze', content=iter([b'{"images":', b'"too-large"}']),
                headers={**self.headers, 'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 413)

    def test_busy_request_is_rejected_without_additional_model_work(self):
        started, release = threading.Event(), threading.Event()
        original = self.agent.analyze
        def delayed(*args, **kwargs):
            started.set()
            release.wait(5)
            return original(*args, **kwargs)
        with patch.object(self.agent, 'analyze', side_effect=delayed), ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.post)
            self.assertTrue(started.wait(3))
            try:
                response = self.post()
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response.json()['state_code'], 9)
            finally:
                release.set()
            self.assertEqual(first.result().status_code, 200)

    def test_openapi_documents_contract(self):
        response = self.client.get('/internal/v2/openapi.json', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn('/internal/v2/analyze', response.json()['paths'])
        schema = response.json()['components']['schemas']['AnalyzeRequest']
        self.assertEqual(schema['properties']['photos']['maxItems'], 3)
        schemas = response.json()['components']['schemas']
        self.assertEqual(len(schemas['PhotoConditionCode']['enum']), 7)
        self.assertIn('knowledge_items', schemas['ImageResult']['properties'])
        self.assertNotIn('/v1/analyze', response.json()['paths'])


class ClientTests(unittest.TestCase):
    def test_connection_refused_and_timeout_have_different_states(self):
        from facial_agent.client import FacialAgentClient
        from urllib.error import URLError
        client = FacialAgentClient('http://127.0.0.1:8766', service_secret=SECRET)
        for error, code in [(URLError(ConnectionRefusedError()), 10), (TimeoutError(), 9)]:
            with patch('facial_agent.client.build_opener') as opener:
                opener.return_value.open.side_effect = error
                result = client.analyze(envelope([photo(b'fixture')]))
            self.assertEqual(result['state_code'], code)

    def test_request_is_signed_and_not_retried(self):
        from facial_agent.client import FacialAgentClient
        from facial_agent.service_auth import verify_token
        client = FacialAgentClient('http://127.0.0.1:8766', service_secret=SECRET)
        with patch('facial_agent.client.build_opener') as opener:
            opener.return_value.open.side_effect = TimeoutError()
            client.analyze(envelope([photo(b'fixture')]))
        self.assertEqual(opener.return_value.open.call_count, 1)
        request = opener.return_value.open.call_args.args[0]
        verify_token(request.get_header('Authorization'), SECRET, 'test-hospital', request.data)


class CancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_holds_capacity_until_model_thread_finishes(self):
        agent = ConsultationAgent('/missing.ttf', analyzer=test_analyzer(), knowledge_index=test_index())
        buffer = BytesIO()
        Image.new('RGB', (400, 400), 'gray').save(buffer, 'PNG')
        data = buffer.getvalue()
        app = create_app(agent=agent, reader=FixtureReader(data), artifact_client=FixtureArtifacts(), service_secret=SECRET, env_file='/dev/null')
        payload = envelope([photo(data)])
        started, release = threading.Event(), threading.Event()
        original = agent.analyze
        def delayed(*args, **kwargs):
            started.set()
            release.wait(5)
            return original(*args, **kwargs)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            with patch.object(agent, 'analyze', side_effect=delayed), patch('facial_agent.vision.request_completion', side_effect=completion_for_payload):
                pending = asyncio.create_task(client.post('/internal/v2/analyze', **signed(payload)))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 3))
                    pending.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await pending
                    response = await client.post('/internal/v2/analyze', **signed(payload))
                    self.assertEqual(response.status_code, 429)
                finally:
                    release.set()
                    await app.state.batch_task
                response = await client.post('/internal/v2/analyze', **signed(payload))
                self.assertEqual(response.status_code, 200)
