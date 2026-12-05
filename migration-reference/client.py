"""Signed URL-only provider client. No automatic retry after uncertain execution."""

import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .contracts import AnalyzeRequest, AnalyzeResponse, failure_response, response_scope
from .service_auth import issue_token


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class FacialAgentClient:
    def __init__(self, base_url: str, *, service_secret: str, timeout: float = 360):
        parsed = urlsplit(base_url)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.path not in ('', '/') or len(service_secret) < 32):
            raise ValueError('FACIAL_CLIENT_CONFIGURATION_INVALID')
        self.base_url, self.timeout, self.service_secret = base_url.rstrip('/'), timeout, service_secret

    def analyze(self, envelope: dict) -> dict:
        model = AnalyzeRequest.model_validate(envelope)
        body = model.model_dump_json().encode('utf-8')
        request = Request(self.base_url + '/internal/v2/analyze', data=body, method='POST',
            headers={'Content-Type': 'application/json',
                     'Authorization': 'Bearer ' + issue_token(self.service_secret, model.institution_id, body)})
        scope = response_scope(model)
        def failed(code, message):
            return failure_response(code=code, message=message, **scope).model_dump(mode='json')
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=self.timeout) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
        except HTTPError as exc:
            return failed(10 if exc.code in (502, 503) else 9, '子Agent接口拒绝请求；请检查当前授权与服务状态')
        except (TimeoutError, socket.timeout):
            return failed(9, '等待子Agent响应超时，执行结果未知；不要自动重试')
        except URLError as exc:
            return failed(9 if isinstance(exc.reason, TimeoutError) else 10, '子Agent不可达或执行结果未知')
        try:
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError
            result = AnalyzeResponse.model_validate_json(raw)
            if any(getattr(result, key) != value for key, value in scope.items()):
                raise ValueError
            if result.images:
                if ([item.photo_id for item in result.images] != [item.photo_id for item in model.photos]
                        or [item.image_index for item in result.images] != list(range(len(model.photos)))):
                    raise ValueError
            elif result.state_code not in (7, 9, 10):
                raise ValueError
            return result.model_dump(mode='json')
        except ValueError:
            return failed(9, '子Agent返回了无效或不对应的接口结果')
