"""服务器部署入口：限制请求体积并隔离各张图片的分析结果。"""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import logging
import os
from uuid import uuid4

from dotenv import dotenv_values
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.openapi.utils import get_openapi
from PIL import ImageFont
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException

from .contracts import AnalyzeRequest, AnalyzeResponse, ImageResult, failure_response, response_scope
from .integration import prepare_images, analyze_image, assemble_response
from .main import ConsultationAgent
from .states import StateCode, STATE_MESSAGES
from .uploads import MAX_BODY_BYTES
from .media import ImageReader, ArtifactClient, OssMediaScope, artifact_scope, remaining_seconds
from .service_auth import verify_token
from .knowledge_store import bind_knowledge_scope

logger = logging.getLogger('facial_agent.api')
API_VERSION = '2.0.0'
ANALYZE_PATH = '/internal/v2/analyze'


def reply(code, message, status, *, request_id='', headers=None, scope=None):
    body = failure_response(request_id or uuid4().hex, code, message, **(scope or {}))
    return JSONResponse(body.model_dump(mode='json'), status_code=status,
                        headers={'Cache-Control': 'no-store', **(headers or {})})


class RequestGuard:
    """限制请求体积，也校验无Content-Length请求的实际字节数。"""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if scope['path'] == ANALYZE_PATH and scope['method'] == 'POST':
            if headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                return await reply(7, 'Content-Type必须为application/json', 415)(scope, receive, send)
            try:
                length = int(headers.get('content-length', '0'))
                if length < 0:
                    raise ValueError
            except ValueError:
                return await reply(7, 'Content-Length无效', 400)(scope, receive, send)
            if length > MAX_BODY_BYTES:
                return await reply(7, '请求体超出限制', 413)(scope, receive, send)
        consumed = 0

        async def limited_receive():
            nonlocal consumed
            try:
                message = await asyncio.wait_for(receive(), timeout=30)
            except TimeoutError:
                raise HTTPException(408, '上传超时') from None
            if message['type'] == 'http.request':
                consumed += len(message.get('body', b''))
                if consumed > (5*1024*1024 if scope['path']=='/internal/v1/validate-image' else MAX_BODY_BYTES):
                    raise HTTPException(413, '请求体超出限制')
            return message

        async def private_send(message):
            if message['type'] == 'http.response.start':
                message.setdefault('headers', []).append((b'cache-control', b'no-store'))
            await send(message)

        await self.app(scope, limited_receive, private_send)


def create_app(*, agent=None, env_file=None, reader=None, artifact_client=None, service_secret=None) -> FastAPI:
    env_file = env_file or os.environ.get('FACIAL_ENV_FILE', '.env')
    values = {**dotenv_values(env_file, interpolate=False), **os.environ}
    service_secret = service_secret if service_secret is not None else values.get('FACIAL_SERVICE_AUTH_SECRET', '')
    hosts = tuple(host.strip().lower() for host in values.get('HUAMEI_MEDIA_ALLOWED_HOSTS', '').split(',') if host.strip())
    oss_scope = OssMediaScope.from_environment(hosts, values)
    reader = reader if reader is not None else ImageReader(hosts, oss_scope=oss_scope)

    @asynccontextmanager
    async def lifespan(app):
        nonlocal agent
        owned_agent = agent is None
        if len(service_secret) < 32:
            raise RuntimeError('FACIAL_SERVICE_AUTH_SECRET_REQUIRED')
        if artifact_client is None and not hosts:
            raise RuntimeError('FACIAL_MEDIA_ALLOWED_HOSTS_REQUIRED')
        app.state.artifacts = artifact_client if artifact_client is not None else ArtifactClient(
            values.get('FACIAL_ARTIFACT_ENDPOINT', ''), hosts, oss_scope=oss_scope)
        if owned_agent:
            font = values.get('FACIAL_FONT_PATH', '')
            ImageFont.truetype(font, 16)
            agent = ConsultationAgent(font, env_file=env_file)
            if agent.startup_error:
                raise RuntimeError('分析服务初始化失败：' + agent.startup_error)
        app.state.agent = agent
        app.state.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='facial-image')
        app.state.batch_task = None
        try:
            yield
        finally:
            # 请求取消不会取消正在运行的模型线程，关闭前等待正在处理的任务。
            if app.state.batch_task is not None:
                await asyncio.shield(app.state.batch_task)
            app.state.executor.shutdown(wait=True, cancel_futures=True)
            if owned_agent:
                agent.analyzer.locator.close()

    app = FastAPI(title='面部分析子Agent API', version=API_VERSION, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(RequestGuard)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # 不回显校验器的input字段，其中可能包含整张照片或调用方密钥。
        return reply(7, '输入不符合面部分析V2契约', 400)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        code = 7 if exc.status_code in (400, 408, 413, 415) else None
        return reply(code, str(exc.detail), exc.status_code)

    @app.post('/internal/v1/validate-image')
    async def validate_upload(request: Request):
        import hmac
        from .uploads import validate_image
        if not hmac.compare_digest(request.headers.get('Authorization',''), 'Bearer '+service_secret):
            return JSONResponse({'error':'未授权'},status_code=401)
        data=bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data)>5*1024*1024: return JSONResponse({'error':'照片超过5MB'},status_code=413)
        try:
            mime=request.headers.get('content-type','')
            if mime not in ('image/jpeg','image/png'): raise ValueError('只接受JPG或PNG照片')
            validate_image(bytes(data),mime,minimum_side=480)
        except Exception:
            return JSONResponse({'error':'照片须为静态JPG或PNG，短边至少480像素，最多2000万像素'},status_code=400)
        return {'valid':True}

    @app.get('/health/live')
    async def live():
        return {'alive': True}

    @app.get('/health/ready')
    async def ready():
        if app.state.agent.startup_error:
            return reply(10, STATE_MESSAGES[10], 503)
        try:
            checker = getattr(app.state.agent.index, 'check_ready', app.state.agent.index.ensure_available)
            await asyncio.to_thread(checker)
        except Exception:
            return reply(10, STATE_MESSAGES[10], 503)
        return {'ready': True, 'api_version': API_VERSION, 'max_images': 3}

    @app.get('/internal/v2/openapi.json', include_in_schema=False)
    async def schema():
        return app.openapi()

    def run_image(payload, index, item):
        with artifact_scope(app.state.artifacts.publisher(payload, payload.photos[index])), \
                bind_knowledge_scope(payload.knowledge_ref.model_dump()):
            remaining_seconds(payload.expires_at)
            result = analyze_image(app.state.agent, payload, index, item[0], item[1])
            remaining_seconds(payload.expires_at)
            return result

    async def run_batch(payload):
        try:
            prepared = await asyncio.to_thread(prepare_images, payload, reader)
        except ValueError:
            return failure_response(code=7, message='照片总大小超出限制', **response_scope(payload))
        loop = asyncio.get_running_loop()
        async def run_one(index, item):
            if isinstance(item, ImageResult):
                return item
            try:
                return await loop.run_in_executor(app.state.executor, run_image, payload, index, item)
            except Exception:
                logger.error('image_failed request_id=%s image_index=%s', payload.request_id, index)
                return ImageResult(photo_id=payload.photos[index].photo_id, image_index=index,
                    state_code=StateCode.SERVICE_ERROR, message='分析服务内部异常，未生成报告')
        return assemble_response(payload, await asyncio.gather(*(run_one(i, item) for i, item in enumerate(prepared))))

    @app.post(ANALYZE_PATH, response_model=AnalyzeResponse,
              openapi_extra={'requestBody': {'required': True, 'content': {
                  'application/json': {'schema': {'$ref': '#/components/schemas/AnalyzeRequest'}}}}},
              responses={400: {'model': AnalyzeResponse},
                         429: {'model': AnalyzeResponse}, 503: {'model': AnalyzeResponse}})
    async def analyze(request: Request):
        # Authenticate the original body before downloading photos or initializing request work.
        body = await request.body()
        try:
            import json
            wire = json.loads(body)
            if not isinstance(wire, dict) or not isinstance(wire.get('institution_id'), str):
                raise ValueError
            verify_token(request.headers.get('Authorization', ''), service_secret, wire['institution_id'], body)
        except Exception:
            return reply(None, '请求未获授权', 401)
        try:
            payload = AnalyzeRequest.model_validate(wire)
            remaining_seconds(payload.expires_at)
        except Exception:
            return reply(7, '输入不符合面部分析V2契约或执行授权已过期', 400)
        scope = response_scope(payload)
        scope.pop('request_id')
        if app.state.agent.startup_error:
            return reply(10, STATE_MESSAGES[10], 503, request_id=payload.request_id, scope=scope)
        task = app.state.batch_task
        if task is not None and not task.done():
            return reply(9, '服务正在处理其他请求，请稍后重试', 429,
                         request_id=payload.request_id, scope=scope, headers={'Retry-After': '5'})
        task = asyncio.create_task(run_batch(payload))
        app.state.batch_task = task
        # 客户端断开时仍持有容量，防止超时重试造成后台无限堆积。
        result = await asyncio.shield(task)
        if result.state_code == 7 and not result.images:
            return JSONResponse(result.model_dump(mode='json'), status_code=400)
        logger.info('analysis_completed request_id=%s state_code=%s image_count=%s',
                    payload.request_id, result.state_code, len(result.images))
        return result

    def openapi():
        if app.openapi_schema is None:
            document = get_openapi(title=app.title, version=API_VERSION, routes=app.routes)
            request_schema = AnalyzeRequest.model_json_schema(ref_template='#/components/schemas/{model}')
            components = document.setdefault('components', {}).setdefault('schemas', {})
            components.update(request_schema.pop('$defs', {}))
            components['AnalyzeRequest'] = request_schema
            document['components']['securitySchemes'] = {'ServiceSignature': {'type': 'http', 'scheme': 'bearer'}}
            document['paths'][ANALYZE_PATH]['post']['security'] = [{'ServiceSignature': []}]
            app.openapi_schema = document
        return app.openapi_schema
    app.openapi = openapi
    return app


def main():
    parser = argparse.ArgumentParser(description='启动主Agent调用接口')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--env-file', default='.env')
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(create_app(env_file=args.env_file), host=args.host, port=args.port,
                access_log=False, timeout_graceful_shutdown=1200)


if __name__ == '__main__':
    main()
