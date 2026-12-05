import tempfile
import json
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from facial_agent import ConsultationAgent
from support import fixture_slices as build_slices
from dataclasses import asdict
from facial_agent.knowledge_types import knowledge_value
from support import KNOWLEDGE_ITEMS
from facial_agent.landmarks import FaceGeometry

from support import test_analyzer, completion_for_payload, test_index

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name)/'config.db')
        self.agent = ConsultationAgent('/missing/font.ttf', analyzer=test_analyzer(), knowledge_index=test_index())
        patcher = patch('facial_agent.vision.request_completion', side_effect=completion_for_payload)
        patcher.start()
        self.addCleanup(patcher.stop)
        buffer = BytesIO()
        Image.new('RGB', (400,400), 'gray').save(buffer, 'PNG')
        self.data = buffer.getvalue()

    def test_coverage(self):
        index = test_index()
        self.assertEqual(len(index.slices), 20)
        for name, item in zip(KNOWLEDGE_ITEMS, build_slices()):
            record = knowledge_value(item)
            self.assertEqual(record['item_name'], name)
            self.assertTrue(all(record.values()))

    def test_configuration_has_no_recognition_whitelist(self):
        self.assertFalse(Path(self.db).exists())
        self.assertFalse(any(Path(self.temp.name).iterdir()))
        self.assertFalse(hasattr(self.agent, 'db_path'))
        self.assertFalse(hasattr(self.agent.index, 'recognition_whitelist'))

    def test_unknown_knowledge_is_an_explicit_non_match(self):
        trace = []
        result = self.agent.index.retrieve([
            {'title':'鼻翼黑头','location':'鼻翼','observation':'鼻翼可见黑色点状毛孔。','image_index':0},
            {'title':'泪沟','location':'眼下','observation':'下眼睑下方凹陷。','image_index':0}], trace=trace)
        self.assertEqual([x['item_name'] for x in result if x is not None], ['泪沟'])
        self.assertIsNone(trace[0]['matched'])
        self.assertTrue(all(not x['selected'] for x in trace[0]['candidates']))
        self.assertIn('保留问题观察', trace[0]['reason'])

    def test_new_issues_survive_missing_knowledge_and_drawing_rules(self):
        items = [
            {'region_id': 'tear_image_left', 'title': '泪沟', 'location': '画面左侧眼下', 'assessment': 'visible_issue', 'observation': '下眼睑下方可见沟状凹陷。'},
            {'region_id': 'lower_lid_image_left', 'title': '眼下色素沉着', 'location': '画面左侧下眼睑', 'assessment': 'visible_issue', 'observation': '眼下可见较周围颜色深的棕褐色区域。'},
            {'region_id': None, 'title': '鼻翼黑头', 'location': '画面左侧鼻翼', 'assessment': 'visible_issue', 'observation': '鼻翼可见密集黑色点状毛孔。'},
        ]
        content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '光照可观察', 'items': items}]})
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}
        with patch('facial_agent.vision.request_completion', return_value=response), patch('facial_agent.main.facial_mark_render', return_value=self.data) as render:
            result = self.agent.analyze([self.data])
        self.assertTrue(result.success, result.errors)
        self.assertEqual(result.finding_counts, [3])
        self.assertEqual(result.region_counts, [2])
        self.assertEqual(len(render.call_args.args[1]), 2)
        self.assertEqual(result.debug['report']['unmatched_names'], ['眼下色素沉着', '鼻翼黑头'])
        self.assertEqual(result.markdown.count('暂无对应知识'), 2)
        self.assertEqual(result.markdown.count('### 三套方案'), 1)
        self.assertIn('## 鼻翼黑头', result.markdown)
        self.assertIn('暂无适用的企业定位轮廓', result.markdown)
        self.assertNotIn('未识别出有明确可见依据', result.markdown)

    def test_only_unknown_issue_is_reported_without_plan_or_drawing(self):
        content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '光照可观察', 'items': [
            {'region_id': None, 'title': '鼻翼黑头', 'location': '画面左侧鼻翼', 'assessment': 'visible_issue', 'observation': '鼻翼可见密集黑色点状毛孔。'}]}]})
        with patch('facial_agent.vision.request_completion', return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
            result = self.agent.analyze([self.data])
        self.assertTrue(result.success, result.errors)
        self.assertEqual(result.finding_counts, [1])
        self.assertEqual(result.region_counts, [0])
        self.assertEqual(result.image_rendered, [True])
        self.assertIn('## 鼻翼黑头', result.markdown)
        self.assertNotIn('三套方案', result.markdown)
        self.assertNotIn('未识别出有明确可见依据', result.markdown)

    def test_render_failure_preserves_originals(self):
        result = self.agent.analyze([self.data,self.data], age=30,budget=10000)
        self.assertTrue(result.success)
        self.assertEqual(result.annotated_images, [self.data,self.data])
        self.assertEqual(result.image_rendered,[False,False])
        self.assertIn('图片1（画面左侧下眼睑下方）',result.markdown)
        self.assertIn('图片2（画面左侧下眼睑下方）',result.markdown)
        self.assertEqual(result.markdown.count('### 泪沟（面部提升）：'), 1)
        self.assertEqual(len(result.errors),2)
        self.assertFalse(result.is_mock)
        self.assertIn('下眼睑下方可见沟状凹陷。', result.markdown)
        self.assertNotIn('MOCK', result.markdown)

    def test_same_observed_name_with_different_knowledge_keeps_separate_sections(self):
        items = [
            {'region_id': 'tear_image_left', 'title': '眼下凹陷', 'location': '画面左侧眼下',
             'assessment': 'visible_issue', 'observation': '左侧下眼睑下方可见沟状凹陷。'},
            {'region_id': 'tear_image_right', 'title': '眼下凹陷', 'location': '画面右侧眼下',
             'assessment': 'visible_issue', 'observation': '右侧下眼睑下方可见沟状凹陷。'},
        ]
        content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '可观察', 'items': items}]})
        sources = [asdict(build_slices()[index]) for index in (0, 11)]
        with patch('facial_agent.vision.request_completion', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}), \
                patch.object(self.agent.index, 'retrieve', return_value=sources):
            result = self.agent.analyze([self.data])
        self.assertTrue(result.success, result.errors)
        self.assertEqual([item['item_name'] for item in result.knowledge_items], ['泪沟', '泪沟的平整'])
        self.assertEqual(result.markdown.count('### 三套方案'), 2)
        self.assertIn('### 泪沟（面部提升）：', result.markdown)
        self.assertIn('### 泪沟的平整（眼周—9C赋源星光眼）：', result.markdown)
        self.assertEqual(result.markdown.count('图片1（画面左侧眼下）'), 1)
        self.assertEqual(result.markdown.count('图片1（画面右侧眼下）'), 1)

    def test_invalid_input(self):
        for images in ([], [b'broken'], ['path']):
            self.assertFalse(self.agent.analyze(images).success)
        self.assertFalse(self.agent.analyze([self.data],budget=float('nan')).success)

    def test_tool_error_ends_analysis(self):
        with patch('facial_agent.main.knowledge_retrieve_tool',side_effect=RuntimeError('检索故障')):
            result = self.agent.analyze([self.data])
        self.assertFalse(result.success)
        self.assertEqual(result.annotated_images,[])
        self.assertNotIn('三套方案',result.markdown)
        self.assertEqual(result.debug['retrieval']['status'], 'failed')
        self.assertEqual(result.debug['report']['status'], 'not_started')

    def test_debug_matches_model_knowledge_and_report(self):
        result = self.agent.analyze([self.data, self.data])
        debug = result.debug
        raw = json.loads(debug['vision']['raw_output'])
        self.assertEqual(len(raw['images']), 2)
        self.assertEqual(debug['vision']['sent_image_indices'], [0, 1])
        self.assertEqual(debug['validation']['accepted_count'], 2)
        self.assertTrue(all(x['status'] == 'passed' and '白名单' not in x['reason'] for x in debug['validation']['items']))
        self.assertEqual(len(debug['retrieval']['queries']), 1)
        query = debug['retrieval']['queries'][0]
        self.assertEqual(query['matched'], asdict(build_slices()[0]))
        self.assertEqual(len(query['candidates']), 20)
        self.assertEqual([x['item_name'] for x in query['candidates'] if x['selected']], ['泪沟'])
        self.assertEqual([x['rank'] for x in query['candidates']], list(range(1, 21)))
        self.assertEqual(debug['report']['item_names'], ['泪沟'])
        self.assertEqual(debug['report']['status'], 'completed')
        self.assertTrue(all(not x['rendered'] and x['error'] for x in debug['report']['images']))
        serialized = json.dumps(debug, ensure_ascii=False)
        for private in ('test-key', 'Authorization', 'base64', 'data:image', 'reasoning_content'):
            self.assertNotIn(private, serialized)

    def test_debug_retains_invalid_response_and_failed_check(self):
        content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '测试',
                             'items': [{'region_id': 'invented', 'title': '泪沟', 'observation': '无效区域'}]}]})
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': content, 'reasoning_content': '不应展示的推理'}}]}
        with patch('facial_agent.vision.request_completion', return_value=response):
            result = self.agent.analyze([self.data])
        self.assertFalse(result.success)
        self.assertEqual(result.debug['vision']['raw_output'], content)
        self.assertEqual(result.debug['validation']['status'], 'failed')
        self.assertEqual(result.debug['validation']['items'][0]['status'], 'rejected')
        self.assertEqual(result.debug['retrieval']['status'], 'not_started')
        self.assertNotIn('不应展示的推理', json.dumps(result.debug, ensure_ascii=False))

    def test_debug_is_request_local_and_no_face_has_no_model_output(self):
        first = self.agent.analyze([self.data])
        snapshot = json.dumps(first.debug)
        with patch.object(self.agent.analyzer.locator, 'locate', return_value=FaceGeometry((400, 400), 'no_face', '未见人脸')), patch('facial_agent.vision.request_completion') as remote:
            second = self.agent.analyze([self.data])
        remote.assert_not_called()
        self.assertTrue(second.success)
        self.assertEqual(second.debug['vision']['status'], 'skipped')
        self.assertIsNone(second.debug['vision']['raw_output'])
        self.assertEqual(second.debug['validation']['accepted_count'], 0)
        self.assertEqual(second.debug['retrieval']['queries'], [])
        self.assertEqual(json.dumps(first.debug), snapshot)

    def test_positive_regions_never_reach_retrieval_render_or_report(self):
        positives = [
            {'region_id': 'lips_center', 'title': '红唇区', 'location':'画面左侧下眼睑下方','assessment': 'visible_issue', 'observation': '唇部轮廓清晰，上下唇形态自然。'},
            {'region_id': 'chin_center', 'title': '下巴', 'location':'画面左侧下眼睑下方','assessment': 'normal', 'observation': '下巴轮廓可见，形态自然。'},
        ]
        issue = {'region_id': 'tear_image_left', 'title': '泪沟', 'location':'画面左侧下眼睑下方','assessment': 'visible_issue', 'observation': '下眼睑下方可见沟状凹陷。'}
        for items, expected in [(positives, []), (positives + [issue], ['泪沟'])]:
            with self.subTest(expected=expected):
                content = json.dumps({'images': [{'image_index': 0, 'status': 'usable', 'note': '光照可观察', 'items': items}]})
                response = {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}
                with patch('facial_agent.vision.request_completion', return_value=response), patch('facial_agent.main.facial_mark_render', return_value=self.data) as render:
                    result = self.agent.analyze([self.data])
                self.assertTrue(result.success)
                self.assertEqual([x['title'] for x in render.call_args.args[1]], expected)
                self.assertEqual([x['query'] for x in result.debug['retrieval']['queries']], expected)
                self.assertEqual(result.debug['report']['item_names'], expected)
                self.assertEqual(result.region_counts, [len(expected)])
                self.assertEqual(result.debug['validation']['filtered_count'], 2)
                self.assertTrue(all(x['status'] == 'filtered' and '白名单' not in x['reason'] for x in result.debug['validation']['items'][:2]))
                for item in positives:
                    self.assertNotIn(item['observation'], result.markdown)
                    self.assertNotIn('## ' + item['title'], result.markdown)
                if not expected:
                    self.assertIn('未识别出有明确可见依据的面部问题', result.markdown)
                    self.assertNotIn('三套方案', result.markdown)

if __name__ == '__main__':
    unittest.main()
