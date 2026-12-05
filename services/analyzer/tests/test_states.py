"""业务状态必须来源于确定的阶段和异常类型。"""
import json
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from facial_agent import ConsultationAgent
from facial_agent.landmarks import FaceGeometry
from facial_agent.states import aggregate_state, ModelResponseError, UpstreamServiceError
from support import test_analyzer, test_index, completion_for_payload


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.agent = ConsultationAgent('/missing.ttf',
                                       analyzer=test_analyzer(), knowledge_index=test_index())
        image = BytesIO()
        Image.new('RGB', (400, 400), 'gray').save(image, 'PNG')
        self.photo = image.getvalue()

    def test_local_rejections_are_distinct_and_skip_model(self):
        for status, code in [('unclear', 2), ('no_face', 3), ('multiple_faces', 4)]:
            with self.subTest(status=status), patch.object(self.agent.analyzer.locator, 'locate',
                    return_value=FaceGeometry((400, 400), status, '本地不可评估')), patch('facial_agent.vision.request_completion') as remote:
                result = self.agent.analyze([self.photo])
                self.assertEqual(result.state_code, code)
                self.assertEqual(result.image_states, [code])
                remote.assert_not_called()

    def test_model_rejections_are_code_five_even_if_named_no_face(self):
        for status in ('unclear', 'no_face', 'multiple_faces', 'usable', 'partially_observable'):
            response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
                'images': [{'image_index': 0, 'status': status, 'note': '模型观察说明', 'items': []}]})}}]}
            with patch('facial_agent.vision.request_completion', return_value=response):
                result = self.agent.analyze([self.photo])
            self.assertEqual(result.state_code, 6 if status in ('usable', 'partially_observable') else 5)

    def test_success_and_render_failure_are_distinct(self):
        with patch('facial_agent.vision.request_completion', side_effect=completion_for_payload):
            result = self.agent.analyze([self.photo])
        self.assertEqual(result.state_code, 1)
        self.assertEqual(result.image_rendered, [False])

    def test_input_model_service_and_startup_errors(self):
        for images in ([], [self.photo] * 6, [b'broken']):
            self.assertEqual(self.agent.analyze(images).state_code, 7)
        for error, code in [(ModelResponseError('格式错误'), 8), (UpstreamServiceError('网络故障'), 9)]:
            with patch('facial_agent.vision.request_completion', side_effect=error):
                self.assertEqual(self.agent.analyze([self.photo]).state_code, code)
            with patch('facial_agent.vision.request_completion', side_effect=completion_for_payload), patch.object(self.agent.index, 'retrieve', side_effect=error):
                self.assertEqual(self.agent.analyze([self.photo]).state_code, code)
        self.agent.startup_error = '初始化失败'
        self.assertEqual(self.agent.analyze([self.photo]).state_code, 10)

    def test_invalid_json_and_rejected_region_are_code_eight(self):
        for content in ('not-json', json.dumps({'images': []})):
            with patch('facial_agent.vision.request_completion', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}):
                self.assertEqual(self.agent.analyze([self.photo]).state_code, 8)

    def test_batch_summary_rule(self):
        self.assertEqual(aggregate_state([3, 1, 8]), 1)
        self.assertEqual(aggregate_state([6, 4, 3]), 4)
        self.assertEqual(aggregate_state([6, 6]), 6)
