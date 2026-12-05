"""单次请求的分析轨迹；不保存在Agent实例或磁盘中。"""

from contextlib import contextmanager


def new_diagnostics() -> dict:
    return {
        'model': '',
        'vision': {'status': 'not_started', 'local_images': [], 'sent_image_indices': [],
                   'raw_output': None, 'finish_reason': None},
        'validation': {'status': 'not_started', 'items': []},
        'retrieval': {'status': 'not_started', 'method': '语义向量召回 + 模型语义复核',
                      'index_size': 0, 'queries': []},
        'report': {'status': 'not_started', 'item_names': [], 'unmatched_names': [], 'images': []},
    }


@contextmanager
def diagnostic_stage(debug: dict, name: str):
    stage = debug[name]
    stage['status'] = 'running'
    try:
        yield stage
    except Exception as exc:
        stage['status'] = 'failed'
        stage['error'] = str(exc)
        raise
    else:
        if stage['status'] == 'running':
            stage['status'] = 'completed'
