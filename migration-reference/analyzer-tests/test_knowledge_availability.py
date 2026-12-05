import unittest
from unittest.mock import Mock, patch
from io import BytesIO

from PIL import Image

from facial_agent import ConsultationAgent
from facial_agent.knowledge import KnowledgeIndex
from facial_agent.knowledge_store import KnowledgeUnavailable, PostgresKnowledgeRepository
from facial_agent.knowledge_types import DEMO_NOTICE
from support import FixtureRepository, FixtureEmbedder, FixtureReviewer, test_index, test_analyzer, completion_for_payload


class KnowledgeAvailabilityTests(unittest.TestCase):
    def setUp(self):
        stream = BytesIO()
        Image.new('RGB', (400, 400), 'gray').save(stream, 'PNG')
        self.image = stream.getvalue()
        self.index = test_index()
        self.agent = ConsultationAgent('/missing.ttf', analyzer=test_analyzer(), knowledge_index=self.index)

    def test_missing_database_configuration_has_no_static_fallback(self):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(KnowledgeUnavailable):
            PostgresKnowledgeRepository.from_env('/nonexistent-facial-test-env')

    def test_database_failure_during_initialization_never_embeds_static_material(self):
        repository = Mock(spec=FixtureRepository)
        repository.load_release.side_effect = KnowledgeUnavailable('知识数据库不可用')
        with self.assertRaises(KnowledgeUnavailable):
            KnowledgeIndex(repository=repository, reviewer=FixtureReviewer())
        repository.recall.assert_not_called()

    def test_database_failure_before_analysis_does_not_send_photos(self):
        with (patch.object(self.index.repository, 'check_available', side_effect=KnowledgeUnavailable('知识数据库不可用')),
              patch('facial_agent.vision.request_completion') as model):
            result = self.agent.analyze([self.image])
        model.assert_not_called()
        self.assertFalse(result.success)
        self.assertEqual(result.state_code, 9)
        self.assertEqual(result.annotated_images, [])

    def test_database_failure_before_delivery_discards_prepared_report_and_images(self):
        with (patch.object(self.index.repository, 'check_available', side_effect=[None, KnowledgeUnavailable('知识数据库不可用')]),
              patch('facial_agent.vision.request_completion', side_effect=completion_for_payload),
              patch('facial_agent.main.facial_mark_render', return_value=self.image)):
            result = self.agent.analyze([self.image])
        self.assertFalse(result.success)
        self.assertEqual(result.annotated_images, [])
        self.assertEqual(result.knowledge_items, [])
        self.assertEqual(result.unmatched_findings, [])
        self.assertEqual(result.debug['report']['status'], 'completed')
        self.assertNotIn('三套方案', result.markdown)
        self.assertIn('未生成面诊结论', result.markdown)

    def test_database_failure_discards_prepared_unmatched_observations(self):
        with (patch.object(self.index.repository, 'check_available', side_effect=[None, KnowledgeUnavailable('知识数据库不可用')]),
              patch.object(self.index, 'retrieve', return_value=[None]),
              patch('facial_agent.vision.request_completion', side_effect=completion_for_payload),
              patch('facial_agent.main.facial_mark_render', return_value=self.image)):
            result = self.agent.analyze([self.image])
        self.assertFalse(result.success)
        self.assertEqual(result.debug['report']['status'], 'completed')
        self.assertEqual(result.unmatched_findings, [])
        self.assertEqual(result.knowledge_items, [])

    def test_report_and_diagnostics_identify_unapproved_demo_knowledge(self):
        with patch('facial_agent.vision.request_completion', side_effect=completion_for_payload):
            result = self.agent.analyze([self.image])
        self.assertTrue(result.success)
        self.assertIn(DEMO_NOTICE, result.markdown)
        self.assertEqual(result.debug['retrieval']['knowledge_purpose'], 'demo')
        self.assertEqual(result.debug['retrieval']['knowledge_version'], 'test-demo-v1')
