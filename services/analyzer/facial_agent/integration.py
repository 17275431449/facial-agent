"""复用现有分析器，为每张图片提供独立结果并汇总报告。"""

from dataclasses import asdict
from .contracts import AnalyzeRequest, AnalyzeResponse, ImageResult, OutputImage, PhotoCondition, MatchedKnowledge, UnmatchedFinding, response_scope
from .main import ConsultationAgent
from .states import STATE_MESSAGES, StateCode, aggregate_state, PhotoConditionCode, PHOTO_CONDITION_LABELS
from .uploads import MAX_TOTAL_BYTES
from .media import publish_artifact, remaining_seconds
from .report import DISCLAIMER, knowledge_sections, unmatched_sections
from .knowledge_types import DEMO_NOTICE


def photo_condition(assessment: dict) -> PhotoCondition:
    """依据已校验的结构化状态分类，不通过说明文字猜测照片情况。"""
    if assessment['source'] == 'local':
        code = {'unclear': PhotoConditionCode.UNRELIABLE_LOCATION,
                'no_face': PhotoConditionCode.NO_RELIABLE_FACE,
                'multiple_faces': PhotoConditionCode.MULTIPLE_FACES}[assessment['status']]
    else:
        code = {'usable': PhotoConditionCode.OBSERVABLE,
                'partially_observable': PhotoConditionCode.PARTIALLY_OBSERVABLE,
                'unclear': PhotoConditionCode.MODEL_UNOBSERVABLE,
                'no_face': PhotoConditionCode.MODEL_UNOBSERVABLE,
                'multiple_faces': PhotoConditionCode.MODEL_UNOBSERVABLE}[assessment['status']]
    return PhotoCondition(code=code, label=PHOTO_CONDITION_LABELS[code], note=assessment['note'])


def prepare_images(request: AnalyzeRequest, reader) -> list[tuple[bytes, str] | ImageResult]:
    """先完成整批大小校验，再允许发送任何照片到模型服务。"""
    prepared = []
    total = 0
    for index, item in enumerate(request.photos):
        try:
            data = reader.read(item, expires_at=request.expires_at)
            total += len(data)
            prepared.append((data, item.mime_type))
        except Exception:
            note = '图片不可读取或不符合校验要求；请重新上传有效的静态照片'
            prepared.append(ImageResult(photo_id=item.photo_id, image_index=index,
                state_code=StateCode.INVALID_INPUT,
                message=note, photo_condition=PhotoCondition(code=PhotoConditionCode.INVALID_FILE,
                    label=PHOTO_CONDITION_LABELS[PhotoConditionCode.INVALID_FILE], note=note)))
    if total > MAX_TOTAL_BYTES:
        raise ValueError('照片总大小不得超过20MB')
    return prepared


def analyze_image(agent: ConsultationAgent, request: AnalyzeRequest, index: int, data: bytes, mime: str) -> ImageResult:
    result = agent.analyze([data], age=request.age, budget=request.budget, image_numbers=[index + 1],
                           message=request.message, focus_areas=request.focus_areas)
    code = StateCode(result.state_code)
    output = ImageResult(photo_id=request.photos[index].photo_id, image_index=index,
                         state_code=code, message=STATE_MESSAGES[code])
    # 后续检索失败也保留已经完成的照片判断；视觉结果未通过校验时保持null。
    if result.image_assessments:
        output.photo_condition = photo_condition(result.image_assessments[0])
    elif code == StateCode.INVALID_INPUT:
        output.photo_condition = PhotoCondition(code=PhotoConditionCode.INVALID_FILE,
            label=PHOTO_CONDITION_LABELS[PhotoConditionCode.INVALID_FILE], note=STATE_MESSAGES[code])
    if not result.success:
        # 接口仅返回稳定分类；详细模型响应保留在本地调试通道中。
        output.report = f'图片{index + 1}：{output.message}，本次未生成分析报告。'
        return output
    assessment = result.image_assessments[0]
    output.message = STATE_MESSAGES[code] if code in (1, 6) else assessment['note']
    output.report = result.markdown
    output.finding_count = result.finding_counts[0]
    output.knowledge_items = [MatchedKnowledge(**{key: value for key, value in item.items() if key != 'image_index'})
                              for item in result.knowledge_items if item['image_index'] == 0]
    output.unmatched_findings = [UnmatchedFinding(**{key: value for key, value in item.items() if key != 'image_index'})
                                 for item in result.unmatched_findings if item['image_index'] == 0]
    regions = result.region_counts[0]
    rendered = result.image_rendered[0]
    if code == 1:
        matched = len(output.knowledge_items)
        output.knowledge_status = 'matched' if matched == output.finding_count and matched else 'partial' if matched else 'unmatched'
        if output.knowledge_status != 'matched':
            output.warnings.append('部分或全部问题暂无对应知识，仅保留观察，不生成这些问题的成因或方案')
        if regions and not rendered:
            output.annotation_status = 'failed'
            output.warnings.append('绘图失败，返回原图；文字报告仍可使用')
        elif not regions:
            output.annotation_status = 'unavailable'
            output.warnings.append('暂无适用的企业定位轮廓，返回原图及文字报告')
        else:
            output.annotated_count = regions
            output.annotation_status = 'complete' if regions == output.finding_count else 'partial'
            if output.annotation_status == 'partial':
                output.warnings.append('部分问题暂无适用的企业定位轮廓，仅标注有规则的部位')
    annotated = output.annotated_count > 0
    remaining_seconds(request.expires_at)
    artifact = publish_artifact(result.annotated_images[0] if annotated else data,
        'image/jpeg' if annotated else mime, 'result-annotated' if annotated else 'result-original')
    output.image = OutputImage(**asdict(artifact),
        kind='annotated' if annotated else 'original')
    return output


def assemble_response(request: AnalyzeRequest, images: list[ImageResult]) -> AnalyzeResponse:
    codes = [int(image.state_code) for image in images]
    code = aggregate_state(codes)
    partial = 1 in codes and any(value != 1 for value in codes)
    # 汇总结构化观察，不能拼接逐图报告，否则同一知识部位的方案会重复出现。
    lines = ['# 一次性面部外观分析', DEMO_NOTICE, '## 照片情况']
    for image in images:
        condition = image.photo_condition
        description = f"{condition.label}。{condition.note.rstrip('。；;')}" if condition else '尚未完成可靠的照片情况判断'
        lines.append(f'图片{image.image_index + 1}（{image.photo_id}）：{description}。处理结果：{image.message}')
        lines.extend(f'图片{image.image_index + 1}：{warning}' for warning in image.warnings)
    if request.age is not None:
        lines.append(f'输入年龄：{request.age}岁。')
    if request.budget is not None:
        lines.append(f'输入预算：{request.budget:g}元；知识库没有价格，不能判断预算可覆盖哪些项目。')
    if request.age is not None and request.age < 18:
        lines.append('未成年人不输出个体化医美治疗推荐；下列仅为原始资料展示。')
    lines.extend(knowledge_sections([{**item.model_dump(), 'image_number': image.image_index + 1}
                                     for image in images for item in image.knowledge_items]))
    lines.extend(unmatched_sections([{**item.model_dump(), 'image_number': image.image_index + 1}
                                     for image in images for item in image.unmatched_findings]))
    report = '\n\n'.join(lines + [DISCLAIMER])
    return AnalyzeResponse(**response_scope(request), state_code=StateCode(code),
        message='部分照片识别成功，请检查每张照片的状态' if partial else STATE_MESSAGES[code],
        partial_success=partial, state_codes=[StateCode(value) for value in dict.fromkeys(codes)],
        images=images, report=report)
