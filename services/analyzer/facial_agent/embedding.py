"""从主项目向量客户端迁移的查询协议，保持模型、维度和查询指令一致。"""
import json, math, os
from urllib.request import Request, build_opener, ProxyHandler
from .media import NoRedirect

class QueryEmbedding:
    def __init__(self, values):
        self.model=values['HUAMEI_EMBEDDING_MODEL']
        self.dimension=int(values['HUAMEI_EMBEDDING_DIMENSION'])
        self.url=values['HUAMEI_EMBEDDING_BASE_URL'].rstrip('/')+'/services/embeddings/text-embedding/text-embedding'
        self.key=values['HUAMEI_EMBEDDING_API_KEY']
        self.instruct=values['HUAMEI_EMBEDDING_QUERY_INSTRUCT']
        if self.dimension!=1024: raise ValueError('向量维度必须与现有索引的1024维一致')
    def query(self,text):
        payload={'model':self.model,'input':{'texts':[text]},'parameters':{'dimension':self.dimension,'text_type':'query','output_type':'dense','instruct':self.instruct}}
        request=Request(self.url,data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'},method='POST')
        with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=30) as response:
            raw=response.read(200001)
        if len(raw)>200000: raise ValueError('向量响应过大')
        rows=json.loads(raw)['output']['embeddings']
        if len(rows)!=1 or rows[0]['text_index']!=0: raise ValueError('向量响应顺序错误')
        vector=rows[0]['embedding']
        if len(vector)!=self.dimension or any(type(n) not in (int,float) or not math.isfinite(n) for n in vector): raise ValueError('向量响应维度或数值错误')
        return vector
