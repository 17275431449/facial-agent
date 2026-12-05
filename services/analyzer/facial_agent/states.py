"""主Agent接口的业务状态；HTTP状态与业务状态分开使用。"""

from enum import IntEnum, StrEnum


OBSERVABLE_STATUSES = ('usable', 'partially_observable')


class PhotoConditionCode(StrEnum):
    OBSERVABLE = 'observable'
    PARTIALLY_OBSERVABLE = 'partially_observable'
    UNRELIABLE_LOCATION = 'unreliable_location'
    NO_RELIABLE_FACE = 'no_reliable_face'
    MULTIPLE_FACES = 'multiple_faces'
    MODEL_UNOBSERVABLE = 'model_unobservable'
    INVALID_FILE = 'invalid_file'


PHOTO_CONDITION_LABELS = {
    PhotoConditionCode.OBSERVABLE: '照片可观察',
    PhotoConditionCode.PARTIALLY_OBSERVABLE: '局部可观察',
    PhotoConditionCode.UNRELIABLE_LOCATION: '检测到脸，但无法可靠定位',
    PhotoConditionCode.NO_RELIABLE_FACE: '未检测到可靠人脸',
    PhotoConditionCode.MULTIPLE_FACES: '检测到多张人脸',
    PhotoConditionCode.MODEL_UNOBSERVABLE: '本地定位通过，但模型认为无法观察',
    PhotoConditionCode.INVALID_FILE: '图片文件不符合要求',
}


class StateCode(IntEnum):
    SUCCESS = 1
    UNRELIABLE_LOCATION = 2
    NO_FACE = 3
    MULTIPLE_FACES = 4
    MODEL_UNOBSERVABLE = 5
    NO_ISSUE = 6
    INVALID_INPUT = 7
    INVALID_MODEL_OUTPUT = 8
    SERVICE_ERROR = 9
    UNAVAILABLE = 10


STATE_MESSAGES = {
    1: '识别成功', 2: '检测到脸但无法可靠定位', 3: '未检测到可靠人脸',
    4: '检测到多张人脸', 5: 'DeepSeek判断无法观察', 6: '没有识别到明确问题',
    7: '上传文件或输入参数不符合要求', 8: '模型返回结果不符合格式',
    9: '模型或检索服务异常', 10: '后台服务未运行或启动失败',
}


class ModelResponseError(ValueError):
    state_code = StateCode.INVALID_MODEL_OUTPUT


class UpstreamServiceError(ValueError):
    state_code = StateCode.SERVICE_ERROR


class InvalidInputError(ValueError):
    state_code = StateCode.INVALID_INPUT


def exception_state(exc: Exception) -> StateCode:
    """工具包装异常时沿原因链保留类型，不通过报错文案猜测状态。"""
    current = exc
    while current is not None:
        if isinstance(current, (ModelResponseError, UpstreamServiceError, InvalidInputError)):
            return current.state_code
        current = current.__cause__
    return StateCode.SERVICE_ERROR


def aggregate_state(codes: list[int]) -> int:
    """有成功图片则返回1；否则按输入顺序返回首个非6状态，全为6时返回6。"""
    if 1 in codes:
        return 1
    return next((int(code) for code in codes if code != 6), 6)
