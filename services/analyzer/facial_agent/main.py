import math
from dataclasses import dataclass, field
from .knowledge_types import DEMO_NOTICE
from .vision import DeepSeekVisionAnalyzer, VisionSettings
from .knowledge import KnowledgeIndex
from .tools import visual_analyze_tool, knowledge_retrieve_tool
from .render import facial_mark_render
from .diagnostics import diagnostic_stage, new_diagnostics
from .states import StateCode, InvalidInputError, aggregate_state, exception_state, OBSERVABLE_STATUSES
from .uploads import MAX_FILES
from .report import DISCLAIMER, knowledge_sections, unmatched_sections

@dataclass
class AnalysisResult:
    success: bool
    state_code: int = StateCode.SERVICE_ERROR
    image_states: list[int] = field(default_factory=list)
    annotated_images: list[bytes] = field(default_factory=list)
    markdown: str = ""
    errors: list[str] = field(default_factory=list)
    image_rendered: list[bool] = field(default_factory=list)
    is_mock: bool = False
    region_counts: list[int] = field(default_factory=list)
    finding_counts: list[int] = field(default_factory=list)
    model: str = ""
    image_assessments: list[dict] = field(default_factory=list)
    knowledge_items: list[dict] = field(default_factory=list)
    unmatched_findings: list[dict] = field(default_factory=list)
    debug: dict = field(default_factory=new_diagnostics)

class ConsultationAgent:
    def __init__(self, font_path: str, *, env_file: str = ".env", analyzer=None, knowledge_index=None):
        self.font_path = font_path
        self.startup_error = None
        try:
            self.index = knowledge_index if knowledge_index is not None else KnowledgeIndex(env_file=env_file)
            self.analyzer = analyzer if analyzer is not None else DeepSeekVisionAnalyzer(VisionSettings.load(env_file))
        except Exception as exc:
            self.startup_error = str(exc)

    def analyze(self, image_bytes_list: list[bytes], age: int | None = None, budget: float | None = None, *, image_numbers: list[int] | None = None, message: str = '', focus_areas: list[str] | None = None) -> AnalysisResult:
        result = AnalysisResult(success=False)
        try:
            if self.startup_error:
                result.state_code = StateCode.UNAVAILABLE
                raise RuntimeError(self.startup_error)
            result.model = self.analyzer.model
            result.debug['model'] = result.model
            result.debug['retrieval'].update(self.index.describe())
            if not isinstance(image_bytes_list, list) or not 1 <= len(image_bytes_list) <= MAX_FILES or not all(isinstance(x, bytes) and x for x in image_bytes_list):
                raise InvalidInputError("必须传入1至5张非空图片bytes列表")
            numbers = list(range(1, len(image_bytes_list) + 1)) if image_numbers is None else image_numbers
            if len(numbers) != len(image_bytes_list) or any(type(number) is not int or number < 1 for number in numbers):
                raise InvalidInputError('图片展示编号无效')
            if age is not None and (type(age) is not int or not 0 <= age <= 120):
                raise InvalidInputError("age必须为0至120的整数")
            if budget is not None and (type(budget) not in (int,float) or not math.isfinite(budget) or budget < 0):
                raise InvalidInputError("budget必须为非负有限数字，单位人民币元")
            self.index.ensure_available()
            raw = visual_analyze_tool(image_bytes_list, self.analyzer, debug=result.debug,
                                      message=message, focus_areas=focus_areas or [])
            result.model = raw["model"]
            result.image_assessments = raw["image_assessments"]
            with diagnostic_stage(result.debug, 'validation') as validation:
                findings = raw['findings']
                validation['accepted_count'] = len(findings)
                validation['filtered_count'] = sum(x['status'] == 'filtered' for x in validation['items'])
                validation['image_assessments'] = result.image_assessments
                for assessment in result.image_assessments:
                    if assessment['source'] == 'local':
                        code = {'unclear': 2, 'no_face': 3, 'multiple_faces': 4}[assessment['status']]
                    elif assessment['status'] not in OBSERVABLE_STATUSES:
                        code = 5
                    else:
                        code = 1 if any(x['image_index'] == assessment['image_index'] for x in findings) else 6
                    result.image_states.append(code)
            with diagnostic_stage(result.debug, 'retrieval') as retrieval:
                knowledge = knowledge_retrieve_tool(findings, self.index, trace=retrieval['queries'])
                # 按观察逐项保留实际采用的知识，不从调试候选中猜测命中项，也不合并左右不同位置。
                for finding, item in zip(findings, knowledge, strict=True):
                    observation = {'image_index': finding['image_index'], 'observed_problem': finding['title'],
                                   'location': finding['location'], 'current_status': finding['observation']}
                    if item is not None:
                        result.knowledge_items.append({
                            **observation,
                            'item_name': item['item_name'], 'module': item['module'],
                            'cause': item['cause'], 'cause_available': item.get('cause_available') is not False and bool(item['cause']) and not item['cause'].startswith('原始资料未给出独立成因'),
                            'improve_method': item['improve_method'],
                            'plans': {'basic': item['plan_basic'], 'exquisite': item['plan_exquisite'], 'high': item['plan_high']},
                        })
                    else:
                        result.unmatched_findings.append(observation)
            with diagnostic_stage(result.debug, 'report') as report:
                report['item_names'] = list(dict.fromkeys([x['item_name'] for x in result.knowledge_items] +
                                                         [x['observed_problem'] for x in result.unmatched_findings]))
                report['unmatched_names'] = list(dict.fromkeys(finding['title'] for finding, item in zip(findings, knowledge) if item is None))
                for i, data in enumerate(image_bytes_list):
                    image_findings = [x for x in findings if x['image_index'] == i]
                    image_boxes = [x for x in image_findings if x['annotation_status'] == 'available']
                    result.finding_counts.append(len(image_findings))
                    result.region_counts.append(len(image_boxes))
                    image_trace = {'image_index': i, 'finding_count': len(image_findings), 'region_count': len(image_boxes),
                                   'unmarked_count': len(image_findings) - len(image_boxes)}
                    try:
                        rendered = facial_mark_render(data, image_boxes, self.font_path)
                        result.annotated_images.append(rendered)
                        result.image_rendered.append(True)
                        report['images'].append({**image_trace, 'rendered': True})
                    except Exception as exc:
                        # 任务明确要求：单张绘图失败返回该张原始字节并继续。
                        result.annotated_images.append(data)
                        result.image_rendered.append(False)
                        result.errors.append(f"图片{numbers[i]}：{exc}")
                        report['images'].append({**image_trace, 'rendered': False, 'error': str(exc)})
                lines = ["# 一次性面部外观分析", DEMO_NOTICE, f"图片解析模型：{result.model}",
                         "以下为照片可见形态的AI观察及业务知识库参考；照片无法确定形成原因或治疗适用性。",
                         "标注采用企业术前案例与扩展轮廓规则；线条为关键点约束的部位示意，不代表缺陷精确边界。",
                         "年龄与预算仅作辅助信息；知识库没有价格，不能判断预算可覆盖哪些项目。"]
                for assessment in result.image_assessments:
                    lines.append(f"图片{numbers[assessment['image_index']]}观察说明：{assessment['note']}")
                if age is not None:
                    lines.append(f"输入年龄：{age}岁。")
                if budget is not None:
                    lines.append(f"输入预算：{budget:g}元。")
                if age is not None and age < 18:
                    lines.append("未成年人不输出个体化医美治疗推荐；下列仅为原始资料展示。")
                if not findings:
                    if any(x['status'] in OBSERVABLE_STATUSES for x in result.image_assessments):
                        lines.append("本次照片未识别出有明确可见依据的面部问题，不生成部位标注或项目方案。")
                    else:
                        lines.append("照片不具备可评估条件，本次未生成缺陷结论或项目方案。")
                unmarked = [x for x in findings if x['annotation_status'] == 'unavailable']
                if unmarked:
                    positions = '、'.join(f"图片{numbers[x['image_index']]}（{x['location']}）" for x in unmarked)
                    lines.append(f'### 标注说明\n\n{positions}暂无适用的企业定位轮廓，本次保留文字观察。')
                lines.extend(knowledge_sections([{**item, 'image_number': numbers[item['image_index']]}
                                                 for item in result.knowledge_items]))
                lines.extend(unmatched_sections([{**item, 'image_number': numbers[item['image_index']]}
                                                 for item in result.unmatched_findings]))
                if result.errors:
                    lines.append("部分图片标注失败，已返回对应原图；详见errors字段。")
                result.markdown = "\n\n".join(lines+[DISCLAIMER])
            self.index.ensure_available()
            result.success = True
            result.state_code = aggregate_state(result.image_states)
        except Exception as exc:
            if result.state_code != StateCode.UNAVAILABLE:
                result.state_code = exception_state(exc)
            result.annotated_images.clear()
            result.image_rendered.clear()
            result.knowledge_items.clear()
            result.unmatched_findings.clear()
            result.errors.append(str(exc))
            result.debug['error'] = str(exc)
            result.markdown = "# 分析未完成\n\n未生成面诊结论。\n\n" + DISCLAIMER
        return result
