from dataclasses import asdict
import os
from dotenv import dotenv_values
from .knowledge_store import SharedKnowledgeRepository
from .knowledge_types import KnowledgeSlice, DEMO_NOTICE
from .semantic import SemanticReviewer
from .vision import VisionSettings

def retrieval_document(item: KnowledgeSlice) -> str:
    # 共同的模块套餐会淹没具体问题，向量只编码项目及其针对性的知识内容。
    lines = [f'项目：{item.item_name}', f'模块：{item.module}', f'改善内容：{item.improve_method}']
    if item.cause and not item.cause.startswith('原始资料未给出独立成因'):
        lines.append(f'资料成因描述：{item.cause}')
    return '\n'.join(lines)


class KnowledgeIndex:
    top_k = 5
    adoption_threshold = 0.75

    def __init__(self, *, env_file: str = '.env', reviewer=None, repository=None):
        if reviewer is None:
            values = {**dotenv_values(env_file, interpolate=False), **os.environ}
            if values.get('REMOTE_KNOWLEDGE_ENABLED', '').lower() != 'true':
                raise ValueError('语义检索尚未启用：确认允许向模型服务发送企业知识文本后，设置REMOTE_KNOWLEDGE_ENABLED=true')
        self.repository = repository if repository is not None else SharedKnowledgeRepository.from_env(env_file)
        # Production snapshots live only in the verified request context. There
        # is no startup embedding, process-wide tenant index, or file fallback.
        self._fixture_snapshot = None
        if repository is not None:
            self._fixture_snapshot = repository.load_release()
            self._fixture_snapshot.validate()
        self.reviewer = reviewer if reviewer is not None else SemanticReviewer(VisionSettings.load(env_file))

    @property
    def snapshot(self):
        return self._fixture_snapshot or self.repository.load_release()

    @property
    def slices(self):
        return list(self.snapshot.items)

    def check_ready(self):
        if isinstance(self.repository, SharedKnowledgeRepository):
            self.repository.check_ready()
        else:
            self.repository.check_available(self.snapshot)

    def ensure_available(self) -> None:
        self.repository.check_available(self.snapshot)

    def describe(self) -> dict:
        return {'knowledge_version': self.snapshot.version, 'knowledge_purpose': self.snapshot.purpose,
                'knowledge_notice': DEMO_NOTICE if self.snapshot.purpose == 'demo' else '', 'source_sha256': self.snapshot.source_sha256,
                'content_sha256': self.snapshot.content_sha256,
                'method': 'pgvector语义向量召回 + 模型语义复核', 'embedding_model': self.repository.embedding_model,
                'review_model': self.reviewer.model, 'top_k': self.top_k,
                'adoption_threshold': self.adoption_threshold, 'index_size': len(self.slices)}

    def retrieve(self, findings: list[dict], *, trace: list | None = None) -> list[dict | None]:
        matches = [None] * len(findings)
        if not findings:
            return matches
        groups = {}
        for index, finding in enumerate(findings):
            text = f"问题：{finding['title']}\n位置：{finding['location']}\n观察：{finding['observation']}"
            if text not in groups:
                groups[text] = {'query_id': len(groups), 'query': finding['title'], 'query_text': text,
                                'location': finding['location'], 'observation': finding['observation'],
                                'finding_indices': [], 'image_indices': [], 'matched': None, 'reason': '等待语义复核'}
            groups[text]['finding_indices'].append(index)
            if finding['image_index'] not in groups[text]['image_indices']:
                groups[text]['image_indices'].append(finding['image_index'])
        recalls = self.repository.recall(list(groups), self.snapshot)
        requests = []
        for row, query in enumerate(groups.values()):
            candidates = []
            shortlist = []
            for rank, recalled in enumerate(recalls[row], 1):
                index, score = recalled['ordinal'], recalled['score']
                item = self.slices[index]
                item_id = f'kb-{index}'
                candidates.append({'rank': rank, 'item_id': item_id, 'item_name': item.item_name, 'module': item.module,
                                   'score': float(score), 'review_score': None, 'selected': False,
                                   'reason': '等待语义复核' if rank <= self.top_k else f'未进入前{self.top_k}个语义候选'})
                if rank <= self.top_k:
                    shortlist.append({'item_id': item_id, 'item_name': item.item_name, 'module': item.module,
                                      'cause': item.cause, 'cause_available': bool(item.cause) and not item.cause.startswith('原始资料未给出独立成因'), 'improve_method': item.improve_method})
            query['candidates'] = candidates
            if trace is not None:
                trace.append(query)
            if shortlist:
                requests.append({'query_id': query['query_id'], 'problem': {'title': query['query'],
                                 'location': query['location'], 'observation': query['observation']}, 'candidates': shortlist})
        reviews = self.reviewer.review(requests) if requests else {}
        for query in groups.values():
            eligible = []
            for candidate in query['candidates'][:self.top_k]:
                review = reviews[query['query_id']][candidate['item_id']]
                candidate.update(review)
                if review['relevant'] and review['review_score'] >= self.adoption_threshold:
                    eligible.append(candidate)
            if eligible:
                winner = max(eligible, key=lambda candidate: (candidate['review_score'], candidate['score']))
                winner['selected'] = True
                item_index = int(winner['item_id'].removeprefix('kb-'))
                query['matched'] = asdict(self.slices[item_index])
                query['reason'] = f"语义复核通过（{winner['review_score']:.2f}），采用「{winner['item_name']}」：{winner['reason']}"
                for index in query['finding_indices']:
                    matches[index] = query['matched']
            else:
                query['reason'] = '候选语义复核未通过采用阈值，暂无对应知识；保留问题观察，不生成该问题的成因或方案'
            for candidate in query['candidates'][:self.top_k]:
                if candidate['selected']:
                    candidate['decision'] = '采用（语义匹配）'
                elif not candidate['relevant']:
                    candidate['decision'] = '不采用（语义不对应）'
                elif candidate['review_score'] < self.adoption_threshold:
                    candidate['decision'] = '不采用（复核分不足）'
                else:
                    candidate['decision'] = '不采用（已选择更相关条目）'
            for candidate in query['candidates'][self.top_k:]:
                candidate['decision'] = '未复核（召回排名靠后）'
        return matches
