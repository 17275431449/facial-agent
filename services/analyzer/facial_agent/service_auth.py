"""Verify the existing Huamei service HMAC wire without importing another service."""

import base64
import hashlib
import hmac
import json
import time


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def issue_token(secret: str, institution_id: str, body: bytes, *, now: int | None = None) -> str:
    issued = int(time.time() if now is None else now)
    header = _encode(json.dumps({'alg': 'HS256', 'typ': 'HMAC-JWT'}, separators=(',', ':'), sort_keys=True).encode())
    payload = _encode(json.dumps({'sub': 'huamei-agent-orchestrator', 'aud': 'huamei.facial-provider',
        'tenant_id': institution_id, 'authorization_context_hash': hashlib.sha256(body).hexdigest(),
        'iat': issued, 'exp': issued + 60}, separators=(',', ':'), sort_keys=True).encode())
    message = f'{header}.{payload}'
    return message + '.' + _encode(hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest())


def verify_token(authorization: str, secret: str, institution_id: str, body: bytes) -> None:
    try:
        if len(secret) < 32 or not authorization.startswith('Bearer '):
            raise ValueError
        token = authorization[7:]
        if len(token) > 8192:
            raise ValueError
        header, payload, signature = token.split('.')
        expected = _encode(hmac.new(secret.encode(), f'{header}.{payload}'.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        metadata, claims = json.loads(_decode(header)), json.loads(_decode(payload))
        now = int(time.time())
        if (metadata != {'alg': 'HS256', 'typ': 'HMAC-JWT'}
                or claims.get('aud') != 'huamei.facial-provider'
                or claims.get('tenant_id') != institution_id
                or claims.get('authorization_context_hash') != hashlib.sha256(body).hexdigest()
                or not isinstance(claims.get('sub'), str) or not claims['sub']
                or type(claims.get('iat')) is not int or type(claims.get('exp')) is not int
                or not 0 < claims['exp'] - claims['iat'] <= 120
                or claims['iat'] > now + 30 or claims['exp'] <= now):
            raise ValueError
    except Exception:
        raise ValueError('FACIAL_SERVICE_AUTHORIZATION_INVALID') from None
