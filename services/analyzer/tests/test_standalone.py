"""独立检索协议与图片上传边界回归，不调用真实模型。"""
import json,unittest
from unittest.mock import patch,MagicMock
from io import BytesIO
from PIL import Image
from fastapi.testclient import TestClient
from facial_agent.embedding import QueryEmbedding
from facial_agent.api import create_app
from facial_agent import ConsultationAgent
from facial_agent.knowledge_store import SharedKnowledgeRepository,bind_knowledge_scope,KnowledgeUnavailable
from media_support import SECRET,FixtureReader,FixtureArtifacts,envelope
from support import test_analyzer,test_index

class StandaloneTests(unittest.TestCase):
 def test_embedding_protocol_and_dimension(self):
  settings={'HUAMEI_EMBEDDING_MODEL':'same-model','HUAMEI_EMBEDDING_DIMENSION':'1024','HUAMEI_EMBEDDING_BASE_URL':'https://model.example/api/v1','HUAMEI_EMBEDDING_API_KEY':'secret','HUAMEI_EMBEDDING_QUERY_INSTRUCT':'shared-instruct'}
  response=MagicMock();response.__enter__.return_value.read.return_value=json.dumps({'output':{'embeddings':[{'text_index':0,'embedding':[0.1]*1024}]}}).encode()
  opener=MagicMock();opener.open.return_value=response
  with patch('facial_agent.embedding.build_opener',return_value=opener):
   result=QueryEmbedding(settings).query('眼周')
  self.assertEqual(len(result),1024)
  body=json.loads(opener.open.call_args.args[0].data)
  self.assertEqual(body['model'],'same-model');self.assertEqual(body['parameters']['instruct'],'shared-instruct');self.assertEqual(body['parameters']['text_type'],'query')
  with self.assertRaises(ValueError):QueryEmbedding({**settings,'HUAMEI_EMBEDDING_DIMENSION':'768'})
 def test_upload_validation_auth_and_large_valid_png(self):
  import numpy as np
  b=BytesIO();Image.fromarray(np.random.default_rng(3).integers(0,255,(500,500,3),dtype=np.uint8)).save(b,'PNG');data=b.getvalue();self.assertGreater(len(data),128*1024)
  agent=ConsultationAgent('/missing.ttf',analyzer=test_analyzer(),knowledge_index=test_index())
  app=create_app(agent=agent,reader=FixtureReader(data),artifact_client=FixtureArtifacts(),service_secret=SECRET,env_file='/dev/null')
  with TestClient(app) as client:
   self.assertEqual(client.post('/internal/v1/validate-image',content=data,headers={'Content-Type':'image/png'}).status_code,401)
   h={'Content-Type':'image/png','Authorization':'Bearer '+SECRET}
   self.assertEqual(client.post('/internal/v1/validate-image',content=data,headers=h).status_code,200)
   self.assertEqual(client.post('/internal/v1/validate-image',content=b'not an image',headers=h).status_code,400)
