"""Explicit internal operator client; the Node service must authorize the envelope."""

import argparse
import json
import os
import sys
from .client import FacialAgentClient


def main(argv=None):
    parser = argparse.ArgumentParser(description='调用已授权的面部分析任务（从stdin读取Node签发的V2请求）')
    parser.add_argument('--url', required=True, help='内部分析服务地址')
    args = parser.parse_args(argv)
    try:
        body = sys.stdin.buffer.read(128 * 1024 + 1)
        if len(body) > 128 * 1024:
            raise ValueError
        client = FacialAgentClient(args.url, service_secret=os.environ.get('FACIAL_SERVICE_AUTH_SECRET', ''))
        result = client.analyze(json.loads(body))
        # Do not print signed image URLs or capabilities into terminal/log history.
        result['images'] = [{**image, 'image': None} for image in result['images']]
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['state_code'] in (1, 2, 3, 4, 5, 6) else 1
    except Exception:
        print('分析请求无效或服务不可用；须先通过Node取得独立业务授权。', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
