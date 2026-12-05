"""Versioned facial knowledge card shared by the builder and its retrieval API."""
import hashlib
import json

FIELDS = ('item_name', 'module', 'current_status', 'cause', 'improve_method',
          'plan_basic', 'plan_exquisite', 'plan_high')
CARD_TYPE = 'FacialKnowledgeCard'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def content_digest(items):
    return hashlib.sha256(canonical(items).encode()).hexdigest()


def validate_card(metadata):
    payload = metadata.get('structured_card', {})
    if payload.get('card_type') != CARD_TYPE:
        raise ValueError('FACIAL_KNOWLEDGE_CARD_REQUIRED')
    card = payload.get('card', {})
    item = card.get('item', {})
    if (set(item) not in (set(FIELDS), set(FIELDS) | {'cause_available'})
            or any(not isinstance(item[key], str) or not (0 if key == 'cause' and item.get('cause_available') is False else 1) <= len(item[key]) <= 10000 for key in FIELDS)
            or ('cause_available' in item and (type(item['cause_available']) is not bool or item['cause_available'] != bool(item['cause'])))
            or type(card.get('ordinal')) is not int or not 0 <= card['ordinal'] < 20
            or card.get('knowledge_purpose') not in {'demo', 'release'}
            or not isinstance(card.get('knowledge_version'), str) or not 1 <= len(card['knowledge_version']) <= 80):
        raise ValueError('FACIAL_KNOWLEDGE_CARD_INVALID')
    for key in ('source_sha256', 'content_sha256'):
        value = card.get(key)
        if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise ValueError('FACIAL_KNOWLEDGE_HASH_INVALID')
    if metadata.get('source_sha256') != card['source_sha256']:
        raise ValueError('FACIAL_KNOWLEDGE_SOURCE_MISMATCH')
    return card


def retrieval_document(item):
    lines = [f"项目：{item['item_name']}", f"模块：{item['module']}", f"改善内容：{item['improve_method']}"]
    if item['cause'] and not item['cause'].startswith('原始资料未给出独立成因'):
        lines.append(f"资料成因描述：{item['cause']}")
    return '\n'.join(lines)


def facial_part(row):
    card = validate_card(row['metadata'])
    # One item is one vector. Repeated module plans never dilute its embedding.
    if row['body'] != canonical(card['item']):
        raise ValueError('FACIAL_KNOWLEDGE_BODY_MISMATCH')
    return dict(category='facial', facet='other', content_kind='structured_field',
                content=row['body'], structured={'facial_knowledge': card},
                embedding_text=retrieval_document(card['item']))


def validate_snapshot(rows):
    cards = [validate_card(row['metadata']) for row in rows]
    if len(cards) != 20 or {card['ordinal'] for card in cards} != set(range(20)):
        raise ValueError('FACIAL_KNOWLEDGE_COUNT_INVALID')
    cards.sort(key=lambda card: card['ordinal'])
    descriptor = {key: cards[0][key] for key in ('knowledge_version', 'knowledge_purpose', 'source_sha256', 'content_sha256')}
    if any(any(card[key] != value for key, value in descriptor.items()) for card in cards):
        raise ValueError('FACIAL_KNOWLEDGE_VERSION_MISMATCH')
    items = [card['item'] for card in cards]
    if len({item['item_name'] for item in items}) != 20 or len({item['module'] for item in items}) != 4:
        raise ValueError('FACIAL_KNOWLEDGE_ASSOCIATION_INVALID')
    plans = {}
    for item in items:
        plan = tuple(item[key] for key in FIELDS[-3:])
        if item['module'] in plans and plans[item['module']] != plan:
            raise ValueError('FACIAL_KNOWLEDGE_ASSOCIATION_INVALID')
        plans[item['module']] = plan
    if content_digest(items) != descriptor['content_sha256']:
        raise ValueError('FACIAL_KNOWLEDGE_CONTENT_MISMATCH')
    return {**descriptor, 'items': items}
