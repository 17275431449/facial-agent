"""主Agent请求与响应结构；不向调用方返回内部调试内容。"""

from typing import Literal
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from .states import PhotoConditionCode, StateCode

UUID_PATTERN = r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class ImageInput(Contract):
    photo_id: str = Field(pattern=r'^[A-Za-z0-9_.-]{1,128}$')
    image_url: str = Field(pattern=r'^https://', max_length=8192, repr=False)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    mime_type: Literal['image/jpeg', 'image/png']


class KnowledgeReference(Contract):
    knowledge_domain: Literal['facial_analysis']
    tenant_id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{2,63}$')
    index_id: str = Field(pattern=r'^[A-Za-z0-9_.:-]{1,128}$')
    binding_version: int = Field(ge=1)
    knowledge_purpose: Literal['demo', 'release']
    manifest_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    embedding_model: str = Field(min_length=1, max_length=128)
    revoked_item_ids: list[str] = Field(default_factory=list, max_length=500)
    now: str = Field(min_length=1, max_length=64)

    @field_validator('now')
    @classmethod
    def valid_now(cls, value):
        if datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('时间必须包含时区')
        return value


class AnalyzeRequest(Contract):
    schema_version: Literal['huamei.facial-provider-request.v2']
    institution_id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{2,63}$')
    request_id: str = Field(pattern=UUID_PATTERN)
    job_id: str = Field(pattern=UUID_PATTERN)
    execution_id: str = Field(pattern=UUID_PATTERN)
    authorization_id: str = Field(pattern=UUID_PATTERN)
    expires_at: str = Field(min_length=1, max_length=64)
    artifact_token: str = Field(min_length=1, max_length=8192, repr=False)
    knowledge_ref: KnowledgeReference
    photos: list[ImageInput] = Field(min_length=1, max_length=3)
    message: str = Field(default='', max_length=2000)
    focus_areas: list[str] = Field(default_factory=list, max_length=10)
    age: int | None = Field(default=None, ge=0, le=120)
    budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @field_validator('artifact_token')
    @classmethod
    def safe_token(cls, value):
        if any(ord(char) < 33 or ord(char) > 126 for char in value):
            raise ValueError('无效执行凭据')
        return value

    @field_validator('expires_at')
    @classmethod
    def valid_expiry(cls, value):
        if datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('时间必须包含时区')
        return value

    @model_validator(mode='after')
    def unique_image_ids(self):
        if len({image.photo_id for image in self.photos}) != len(self.photos):
            raise ValueError('photo_id不得重复')
        if self.knowledge_ref.tenant_id != self.institution_id:
            raise ValueError('知识机构不匹配')
        if self.request_id != self.execution_id:
            raise ValueError('请求与执行身份不匹配')
        return self


class OutputImage(Contract):
    mime_type: Literal['image/jpeg', 'image/png']
    image_url: str = Field(pattern=r'^https://', max_length=8192, repr=False)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes: int = Field(gt=0, le=5 * 1024 * 1024)
    kind: Literal['annotated', 'original']


class PhotoCondition(Contract):
    code: PhotoConditionCode
    label: str
    note: str = Field(description='本地定位或模型对拍摄条件、可观察范围及局限的说明')


class KnowledgePlans(Contract):
    basic: str
    exquisite: str
    high: str


class UnmatchedFinding(Contract):
    observed_problem: str
    location: str
    current_status: str


class MatchedKnowledge(Contract):
    item_name: str = Field(description='语义匹配后实际采用的知识库部位名称')
    module: str
    observed_problem: str = Field(description='视觉模型识别的问题名称，可以与知识库名称不同')
    location: str = Field(description='照片中的具体位置，左右以画面为准')
    current_status: str = Field(description='照片中实际观察到的问题现状，不使用知识库通用占位文案')
    cause: str = Field(description='知识库的一般成因资料，不代表对本人的成因判断')
    cause_available: bool | None = None
    improve_method: str = Field(description='知识库改善思路原文')
    plans: KnowledgePlans = Field(description='知识库基础、精致、高定三档方案原文，不代表个体化推荐')


class ImageResult(Contract):
    photo_id: str
    image_index: int
    state_code: StateCode
    message: str
    photo_condition: PhotoCondition | None = Field(default=None, description='七种照片情况之一；尚未完成可靠判断时为null')
    knowledge_items: list[MatchedKnowledge] = Field(default_factory=list, description='仅包含语义复核后实际采用的知识条目，按照片观察逐项对应')
    unmatched_findings: list[UnmatchedFinding] = Field(default_factory=list, description='未匹配到知识的明确观察，不生成成因或方案')
    finding_count: int = 0
    annotated_count: int = 0
    annotation_status: Literal['complete', 'partial', 'unavailable', 'failed', 'not_needed'] = 'not_needed'
    knowledge_status: Literal['matched', 'partial', 'unmatched', 'not_needed'] = 'not_needed'
    image: OutputImage | None = None
    report: str = ''
    warnings: list[str] = Field(default_factory=list)


class AnalyzeResponse(Contract):
    schema_version: Literal['huamei.facial-provider-response.v2'] = 'huamei.facial-provider-response.v2'
    institution_id: str = ''
    request_id: str
    job_id: str = ''
    execution_id: str = ''
    authorization_id: str = ''
    state_code: StateCode | None
    message: str
    partial_success: bool = False
    state_codes: list[StateCode] = Field(default_factory=list)
    images: list[ImageResult] = Field(default_factory=list)
    report: str = ''


def failure_response(request_id: str, code: int | None, message: str, **scope) -> AnalyzeResponse:
    return AnalyzeResponse(request_id=request_id, state_code=StateCode(code) if code else None,
                           state_codes=[StateCode(code)] if code else [], message=message, **scope)


def response_scope(request: AnalyzeRequest) -> dict:
    return {key: getattr(request, key) for key in ('institution_id', 'request_id', 'job_id', 'execution_id', 'authorization_id')}
