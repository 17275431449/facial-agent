"""离线测试的定位器与接口响应，不参与应用运行。"""
import json
import numpy as np
from pathlib import Path
from facial_agent.landmarks import FaceGeometry, build_regions
from facial_agent.vision import DeepSeekVisionAnalyzer, VisionSettings
from facial_agent.knowledge import KnowledgeIndex


class FixtureEmbedder:
    """只为离线流程提供可控向量，不用于评价真实语义质量。"""
    model = 'fixture-embedding'

    def encode(self, texts):
        if texts and texts[0].startswith('项目：'):
            return np.eye(len(texts), dtype=np.float32)
        vectors = np.zeros((len(texts), 20), dtype=np.float32)
        for i, text in enumerate(texts):
            vectors[i, 0 if '下眼' in text and '凹陷' in text else 18] = 1
        return vectors


class FixtureReviewer:
    model = 'fixture-reviewer'

    def review(self, queries):
        result = {}
        for query in queries:
            observation = query['problem']['observation']
            result[query['query_id']] = {
                candidate['item_id']: {'relevant': candidate['item_id'] == 'kb-0' and '下眼' in observation and '凹陷' in observation,
                                       'review_score': .95 if candidate['item_id'] == 'kb-0' and '下眼' in observation and '凹陷' in observation else .1,
                                       'reason': '离线测试复核结果'}
                for candidate in query['candidates']
            }
        return result


def test_index(**kwargs):
    return KnowledgeIndex(reviewer=FixtureReviewer(), repository=FixtureRepository())


class FixtureLocator:
    def locate(self,image):
        data=json.loads((Path(__file__).parent/'fixtures/face_points.json').read_text())
        points=[[x*image.width,y*image.height] for x,y in data['points']]
        regions,bbox=build_regions(points,image.size)
        return FaceGeometry(image.size,'usable','测试关键点',regions,bbox)


def fixture_artifact(data, mime, purpose):
    from hashlib import sha256
    from facial_agent.media import Artifact
    return Artifact('https://media.test/' + sha256(data).hexdigest(), sha256(data).hexdigest(), mime, len(data))


def test_analyzer():
    return DeepSeekVisionAnalyzer(VisionSettings('test-key','https://unit-test.invalid/v1','DeepSeek-V4.1-Flash'),
                                  locator=FixtureLocator(), artifact_publisher=fixture_artifact)


def completion_for_payload(settings,payload):
    images=[]
    for part in payload['messages'][1]['content']:
        if part['type']!='text':
            continue
        metadata=json.loads(part['text'])
        if 'image_index' not in metadata:
            continue
        region=next(r for r in metadata['regions'] if r['region_id']=='tear_image_left')
        images.append({'image_index':metadata['image_index'],'status':'usable','note':'离线测试图片说明',
                       'items':[{'region_id':region['region_id'],'title':'泪沟','location':'画面左侧下眼睑下方','assessment':'visible_issue','observation':'下眼睑下方可见沟状凹陷。'}]})
    return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'images':images})}}]}


from facial_agent.knowledge_types import KnowledgeSlice, KnowledgeSnapshot, SOURCE_SHA256


def fixture_slices():
    return [KnowledgeSlice(**item) for item in json.loads(
        (Path(__file__).parent / 'fixtures/knowledge-demo-v1.json').read_text())]


KNOWLEDGE_ITEMS = [item.item_name for item in fixture_slices()]


class FixtureRepository:
    """Explicitly injected nonpersistent test storage; production never imports this."""
    def __init__(self, embedder=None):
        self.embedder = embedder or FixtureEmbedder()
        from facial_agent.knowledge import retrieval_document
        self.vectors = self.embedder.encode([retrieval_document(item) for item in fixture_slices()])

    @property
    def embedding_model(self):
        return self.embedder.model

    def recall(self, queries, snapshot):
        scores = self.embedder.encode(queries) @ self.vectors.T
        return [[{'ordinal': int(ordinal), 'score': float(row[ordinal])}
                 for ordinal in np.argsort(-row, kind='stable')] for row in scores]

    def load_release(self):
        return KnowledgeSnapshot('test-demo-v1', SOURCE_SHA256,
            '1d49f49929e3515044d15a60bb5606f3d0793e6f836538f8d1425dc42c33ecad', tuple(fixture_slices()))

    def check_available(self, snapshot):
        snapshot.validate()
