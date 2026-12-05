"""Bounded private media transport. No storage credentials or file fallbacks."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .states import UpstreamServiceError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class OssMediaScope:
    host: str
    prefix: str

    @classmethod
    def from_environment(cls, hosts, values):
        if 'HUAMEI_MEDIA_OSS_HOST' not in values and 'HUAMEI_MEDIA_OSS_PREFIX' not in values:
            return None
        host = values.get('HUAMEI_MEDIA_OSS_HOST') or ''
        prefix = values.get('HUAMEI_MEDIA_OSS_PREFIX') or ''
        public_bucket = re.fullmatch(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\.oss-[a-z0-9-]+\.aliyuncs\.com', host)
        if (host not in hosts or not public_bucket or host.endswith('-internal.aliyuncs.com')
                or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9/_-]{0,159}', prefix)
                or prefix.endswith('/') or '//' in prefix):
            raise ValueError('MEDIA_OSS_SCOPE_INVALID')
        return cls(host, prefix)

    def check(self, url):
        if url.hostname.rstrip('.') != self.host:
            return
        prefix = f'/{self.prefix}/'
        if not url.path.startswith(prefix):
            raise ValueError('MEDIA_URL_INVALID')
        # Node signs canonical ASCII keys. Check raw segments so HTTP clients
        # cannot reinterpret escapes or dot segments. The signature stays intact.
        for part in url.path[len(prefix):].split('/'):
            if part in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9._~-]+', part):
                raise ValueError('MEDIA_URL_INVALID')


def validate_image_url(value: str, hosts: tuple[str, ...], oss_scope: OssMediaScope | None = None) -> str:
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.hostname not in hosts
                or parsed.username is not None or parsed.password is not None or parsed.fragment or parsed.port not in (None, 443)
                or '\\' in value or parsed.hostname == 'localhost' or any(ord(char) < 33 for char in value)):
            raise ValueError
        try:
            ipaddress.ip_address(parsed.hostname)
        except ValueError:
            if oss_scope is not None:
                oss_scope.check(parsed)
            return value
        raise ValueError
    except (ValueError, TypeError):
        raise ValueError('IMAGE_URL_REJECTED') from None


def remaining_seconds(expires_at: str) -> float:
    try:
        expires = datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
        if expires.tzinfo is None:
            raise ValueError
        remaining = (expires - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            raise ValueError
        return remaining
    except (ValueError, TypeError):
        raise UpstreamServiceError('FACIAL_EXECUTION_EXPIRED') from None


def _read_bounded(response, maximum: int, timeout: float) -> bytes:
    length = response.headers.get('Content-Length')
    if length is not None and (not length.isdecimal() or int(length) > maximum):
        raise ValueError('MEDIA_SIZE_INVALID')
    deadline = time.monotonic() + timeout
    data = bytearray()
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError
        chunk = response.read(min(65536, maximum + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > maximum:
            raise ValueError('MEDIA_SIZE_INVALID')
    if length is not None and len(data) != int(length):
        raise ValueError('MEDIA_SIZE_INVALID')
    return bytes(data)


class ImageReader:
    def __init__(self, allowed_hosts: tuple[str, ...], *, oss_scope: OssMediaScope | None = None):
        self.allowed_hosts = allowed_hosts
        self.oss_scope = oss_scope

    def read(self, photo, *, expires_at: str) -> bytes:
        from .uploads import MAX_FILE_BYTES, validate_image
        validate_image_url(photo.image_url, self.allowed_hosts, self.oss_scope)
        timeout = min(15.0, remaining_seconds(expires_at))
        try:
            request = Request(photo.image_url, headers={'Accept': photo.mime_type}, method='GET')
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise ValueError
                content_type = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
                if content_type != photo.mime_type:
                    raise ValueError
                data = _read_bounded(response, MAX_FILE_BYTES, timeout)
            remaining_seconds(expires_at)
            validate_image(data, photo.mime_type, photo.sha256, minimum_side=480)
            return data
        except Exception:
            raise ValueError('IMAGE_DOWNLOAD_OR_INTEGRITY_FAILED') from None


@dataclass(frozen=True)
class Artifact:
    image_url: str
    sha256: str
    mime_type: str
    size_bytes: int


_current_publisher = ContextVar('facial_artifact_publisher', default=None)


@contextmanager
def artifact_scope(publisher):
    token = _current_publisher.set(publisher)
    try:
        yield
    finally:
        _current_publisher.reset(token)


def publish_artifact(data: bytes, mime: str, purpose: str) -> Artifact:
    publisher = _current_publisher.get()
    if publisher is None:
        raise UpstreamServiceError('FACIAL_ARTIFACT_AUTHORIZATION_REQUIRED')
    return publisher(data, mime, purpose)


class ArtifactClient:
    """Only the configured Node endpoint receives binary artifacts and capabilities."""
    def __init__(self, endpoint: str, allowed_hosts: tuple[str, ...], *, oss_scope: OssMediaScope | None = None):
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or parsed.path != '/internal/v1/facial-artifacts'):
            raise ValueError('FACIAL_ARTIFACT_ENDPOINT_INVALID')
        self.endpoint, self.allowed_hosts = endpoint, allowed_hosts
        self.oss_scope = oss_scope

    def publisher(self, request, photo):
        def publish(data: bytes, mime: str, purpose: str) -> Artifact:
            from .uploads import validate_image
            if purpose not in ('model-input', 'result-annotated', 'result-original'):
                raise ValueError('FACIAL_ARTIFACT_PURPOSE_INVALID')
            validate_image(data, mime)
            digest = hashlib.sha256(data).hexdigest()
            headers = {'Authorization': 'Bearer ' + request.artifact_token, 'Content-Type': mime,
                       'X-Content-SHA256': digest, 'X-Facial-Photo-Id': photo.photo_id,
                       'X-Facial-Purpose': purpose}
            for name in ('institution_id', 'request_id', 'job_id', 'execution_id', 'authorization_id'):
                headers['X-Facial-' + name.replace('_', '-').title()] = getattr(request, name)
            timeout = min(60.0, remaining_seconds(request.expires_at))
            try:
                upload = Request(self.endpoint, data=data, headers=headers, method='POST')
                with build_opener(ProxyHandler({}), NoRedirect()).open(upload, timeout=timeout) as response:
                    if response.status != 200:
                        raise ValueError
                    payload = json.loads(_read_bounded(response, 16384, timeout))
                if not isinstance(payload, dict) or set(payload) != {'image_url', 'sha256', 'mime_type', 'size_bytes'}:
                    raise ValueError
                validate_image_url(payload['image_url'], self.allowed_hosts, self.oss_scope)
                if (payload['sha256'] != digest or payload['mime_type'] != mime
                        or type(payload['size_bytes']) is not int or payload['size_bytes'] != len(data)):
                    raise ValueError
                remaining_seconds(request.expires_at)
                return Artifact(**payload)
            except Exception:
                raise UpstreamServiceError('FACIAL_ARTIFACT_UPLOAD_FAILED') from None
        return publish
