from copy import deepcopy
from io import BytesIO
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from PIL import Image
from facial_agent.landmarks import FaceGeometry
from facial_agent.vision import parse_analysis, VisionSettings, request_completion
from support import test_analyzer, completion_for_payload, FixtureLocator


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.frame=FixtureLocator().locate(Image.new('RGB',(640,800)))
        self.data={'images':[{'image_index':0,'status':'usable','note':'光照可观察',
                             'items':[{'region_id':'tear_image_left','title':'泪沟','location':'画面左侧下眼睑下方','assessment':'visible_issue','observation':'下眼睑下方可见局部凹陷'}]}]}

    def test_coordinates_come_only_from_landmarks(self):
        result=parse_analysis(self.data,[self.frame],'DeepSeek-V4.1-Flash')
        self.assertEqual(result['findings'][0]['path'],self.frame.regions['tear_image_left']['path'])
        self.assertEqual(result['findings'][0]['bbox'],self.frame.regions['tear_image_left']['bbox'])
        self.assertFalse(result['is_mock'])

    def test_partial_observability_is_structured_and_allows_findings(self):
        data = deepcopy(self.data)
        data['images'][0].update(status='partially_observable', note='头发遮挡额头，眼下可观察')
        result = parse_analysis(data, [self.frame], 'test')
        self.assertEqual(result['image_assessments'][0]['status'], 'partially_observable')
        self.assertEqual(len(result['findings']), 1)
        for status in ('unclear', 'no_face', 'multiple_faces', 'invented'):
            data['images'][0]['status'] = status
            with self.assertRaises(ValueError):
                parse_analysis(data, [self.frame], 'test')

    def test_reject_model_coordinates_and_invalid_regions(self):
        for change in ({'bbox':[100,200,300,400]},{'path':[[1,2],[3,4]]},
                       {'region_id':'invented'},{'title':''}):
            data=deepcopy(self.data);data['images'][0]['items'][0].update(change)
            with self.assertRaises(ValueError):
                parse_analysis(data,[self.frame],'test')
        data=deepcopy(self.data);data['images'][0]['items']*=2
        with self.assertRaises(ValueError):
            parse_analysis(data,[self.frame],'test')
        with self.assertRaises(ValueError):
            parse_analysis({'images':self.data['images']*2},[self.frame]*2,'test')

    def test_normal_neutral_negated_and_uncertain_descriptions_are_removed(self):
        descriptions = [
            '唇部轮廓清晰，上下唇形态自然。', '下巴轮廓可见，形态自然。',
            '未见明显凹陷。', '没有下垂或松弛。', '不凹陷也不下垂。',
            '凹陷不明显。', '轮廓清晰，无模糊。', '泪沟的平整可观察。',
            '可能存在凹陷。', '可见阴影，无法判断是否凹陷。', '只有光照阴影。',
        ]
        for observation in descriptions:
            with self.subTest(observation=observation):
                data = deepcopy(self.data)
                data['images'][0]['items'][0]['observation'] = observation
                checks = []
                result = parse_analysis(data, [self.frame], 'test', checks=checks)
                self.assertEqual(result['findings'], [])
                self.assertEqual(checks[0]['status'], 'filtered')
                self.assertTrue(checks[0]['reason'])

    def test_assessment_is_required_and_only_visible_issues_are_kept(self):
        for assessment in ('normal', 'uncertain'):
            data = deepcopy(self.data)
            data['images'][0]['items'][0]['assessment'] = assessment
            self.assertEqual(parse_analysis(data, [self.frame], 'test')['findings'], [])
        for assessment in (None, True, 'unknown'):
            data = deepcopy(self.data)
            data['images'][0]['items'][0]['assessment'] = assessment
            with self.assertRaisesRegex(ValueError, '问题判断类型'):
                parse_analysis(data, [self.frame], 'test')

    def test_only_problem_clauses_remain(self):
        for observation, expected in [
            ('皮肤平整，但下眼睑下方可见沟状凹陷。', '下眼睑下方可见沟状凹陷。'),
            ('未见下垂，但局部可见凹陷。', '局部可见凹陷。'),
            ('两侧轮廓不对称。', '两侧轮廓不对称。'),
            ('局部不饱满。', '局部不饱满。'),
        ]:
            with self.subTest(observation=observation):
                data = deepcopy(self.data)
                data['images'][0]['items'][0]['observation'] = observation
                result = parse_analysis(data, [self.frame], 'test')
                self.assertEqual(result['findings'][0]['observation'], expected)

    def test_free_titles_and_multiple_problems_in_one_region(self):
        data = deepcopy(self.data)
        item = data['images'][0]['items'][0]
        item.update({'title': '眼下色素沉着', 'observation': '眼下可见较周围颜色深的棕褐色区域。'})
        data['images'][0]['items'].append({**item, 'title': '眼下细纹', 'observation': '眼下可见多条细纹。'})
        result = parse_analysis(data, [self.frame], 'test')
        self.assertEqual([x['title'] for x in result['findings']], ['眼下色素沉着', '眼下细纹'])
        self.assertTrue(all(x['annotation_status'] == 'available' for x in result['findings']))

    def test_unmapped_location_does_not_limit_recognition(self):
        data = deepcopy(self.data)
        data['images'][0]['items'] = [{'region_id': None, 'title': '鼻翼黑头', 'location': '画面左侧鼻翼',
                                      'assessment': 'visible_issue', 'observation': '鼻翼可见密集黑色点状毛孔。'}]
        result = parse_analysis(data, [self.frame], 'test')
        self.assertEqual(result['findings'][0]['title'], '鼻翼黑头')
        self.assertEqual(result['findings'][0]['annotation_status'], 'unavailable')
        self.assertNotIn('path', result['findings'][0])
        data['images'][0]['items'][0]['location'] = ''
        with self.assertRaisesRegex(ValueError, '问题位置'):
            parse_analysis(data, [self.frame], 'test')

    def test_more_than_twenty_findings_is_not_a_business_limit(self):
        data = deepcopy(self.data)
        data['images'][0]['items'] = [
            {'region_id': None, 'title': '色斑', 'location': f'面颊第{i}处', 'assessment': 'visible_issue', 'observation': '可见褐色点状色斑。'}
            for i in range(21)
        ]
        self.assertEqual(len(parse_analysis(data, [self.frame], 'test')['findings']), 21)

    def test_model_input_contains_locations_without_allowed_titles(self):
        b = BytesIO(); Image.new('RGB', (400, 400)).save(b, 'PNG')
        with patch('facial_agent.vision.request_completion', side_effect=completion_for_payload) as request:
            test_analyzer().analyze([b.getvalue()])
        payload = request.call_args.args[1]
        import json
        metadata = json.loads(payload['messages'][1]['content'][0]['text'])
        self.assertTrue(all('area' in region and 'titles' not in region for region in metadata['regions']))
        self.assertIn('title自由命名', payload['messages'][0]['content'])

    def test_no_face_skips_remote_call(self):
        analyzer=test_analyzer()
        blank=FaceGeometry((400,400),'no_face','未见人脸')
        b=BytesIO();Image.new('RGB',(400,400)).save(b,'PNG')
        with patch.object(analyzer.locator,'locate',return_value=blank), patch('facial_agent.vision.request_completion') as remote:
            result=analyzer.analyze([b.getvalue()])
        remote.assert_not_called()
        self.assertEqual(result['findings'],[])
        self.assertEqual(result['image_assessments'][0]['status'],'no_face')

    def test_mixed_images_keep_original_indices(self):
        skipped=FaceGeometry((640,800),'multiple_faces','多脸')
        data=deepcopy(self.data);data['images'][0]['image_index']=1
        result=parse_analysis(data,[skipped,self.frame],'test')
        self.assertEqual(result['findings'][0]['image_index'],1)
        self.assertEqual([a['image_index'] for a in result['image_assessments']],[0,1])

    def test_model_failure_never_returns_mock(self):
        b=BytesIO();Image.new('RGB',(400,400)).save(b,'PNG')
        for response in ({'choices':[{'finish_reason':'length'}]},
                         {'choices':[{'finish_reason':'stop','message':{'content':'  '}}]}):
            with patch('facial_agent.vision.request_completion',return_value=response),self.assertRaises(ValueError):
                test_analyzer().analyze([b.getvalue()])

    def test_exif_direction_is_consistent_with_render(self):
        b=BytesIO();img=Image.new('RGB',(800,400));exif=img.getexif();exif[274]=6
        img.save(b,'JPEG',exif=exif)
        with patch('facial_agent.vision.request_completion',side_effect=completion_for_payload):
            result=test_analyzer().analyze([b.getvalue()])
        expected=FixtureLocator().locate(Image.new('RGB',(400,800))).regions['tear_image_left']['bbox']
        self.assertEqual(result['findings'][0]['bbox'],expected)

    def test_missing_configuration_stops(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict('os.environ',{},clear=True),self.assertRaises(ValueError):
            VisionSettings.load(str(Path(directory)/'missing.env'))

    def test_http_error_does_not_leak_credentials(self):
        settings=VisionSettings('secret-test-key','https://unit-test.invalid','test')
        self.assertNotIn('secret-test-key',repr(settings))
        error=HTTPError(settings.base_url,401,'secret-test-key',{},None)
        with patch('facial_agent.vision.build_opener') as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaisesRegex(ValueError,'^模型密钥无效$'):
                request_completion(settings,{})
