"""Pure values shared by the online reader and explicit knowledge import."""

from dataclasses import asdict, dataclass
import hashlib
import json

UPSTREAM_COMMIT = '020b32c64ed0f79c7a2fdd15449358624793146b'
SOURCE_SHA256 = '229e8e6b3e053b90cf9b3ef4570f21e8c926f0c540a0850c10c871ed8f00b9f6'
ITEM_COUNT = 20
MODULE_COUNT = 4
MISSING_CAUSE_PREFIX = '原始资料未给出独立成因'
DEMO_NOTICE = '演示知识资料，尚未完成临床或业务验收；写入数据库不表示内容已经获批。'


@dataclass(frozen=True)
class KnowledgeSlice:
    item_name: str
    module: str
    current_status: str
    cause: str
    improve_method: str
    plan_basic: str
    plan_exquisite: str
    plan_high: str
    cause_available: bool | None = None


def knowledge_value(item):
    # Omitted on old releases: preserve their exact content digest.
    return {key: value for key, value in asdict(item).items() if value is not None}


def content_digest(items: tuple[KnowledgeSlice, ...] | list[KnowledgeSlice]) -> str:
    raw = json.dumps([knowledge_value(item) for item in items], ensure_ascii=False,
                     sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class KnowledgeSnapshot:
    version: str
    source_sha256: str
    content_sha256: str
    items: tuple[KnowledgeSlice, ...]
    purpose: str = 'demo'

    def validate(self) -> None:
        if (self.purpose not in {'demo', 'release'} or self.source_sha256 != SOURCE_SHA256
                or len(self.items) != ITEM_COUNT
                or len({item.item_name for item in self.items}) != ITEM_COUNT
                or len({item.module for item in self.items}) != MODULE_COUNT
                or content_digest(self.items) != self.content_sha256):
            raise ValueError('知识版本、来源、数量或内容哈希不一致')
        plans = {}
        for item in self.items:
            values = knowledge_value(item)
            if (any(not isinstance(value, str) or not value.strip() for key, value in values.items() if key not in {'cause', 'cause_available'})
                    or not isinstance(item.cause, str)
                    or (item.cause_available is None and not item.cause.strip())
                    or (item.cause_available is not None and (type(item.cause_available) is not bool or item.cause_available != bool(item.cause.strip())))):
                raise ValueError('知识字段不完整')
            plan = (item.plan_basic, item.plan_exquisite, item.plan_high)
            if item.module in plans and plans[item.module] != plan:
                raise ValueError('知识项目与模块方案关联不一致')
            plans[item.module] = plan
