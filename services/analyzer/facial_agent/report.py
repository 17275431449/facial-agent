"""网页、逐图接口与多图汇总共用的报告段落。"""

DISCLAIMER = "> AI售前面诊仅为参考分析，不能替代执业医生线下面诊，实际方案请以医生现场评估为准。"


def observation_text(items):
    """保留每张照片、每个位置的观察，仅整理句末标点。"""
    return '；'.join(f"图片{item['image_number']}（{item['location']}）：{item['current_status'].rstrip('。；;')}"
                    for item in items) + '。'


def knowledge_sections(items):
    """按实际采用的知识部位及模块归组，成因和方案每组只展示一次。"""
    groups = {}
    for item in items:
        groups.setdefault((item['item_name'], item['module']), []).append(item)
    lines = []
    for (name, module), observations in groups.items():
        item = observations[0]
        lines.extend([
            f'### {name}（{module}）：',
            '### 部位现状', observation_text(observations),
            '### 形成原因', f"以下为资料中的一般性描述，不是对本人的成因判断：{item['cause']}",
            '### 改善思路', f"业务资料原文（需医生核实适用性）：{item['improve_method']}",
            '### 三套方案（基础/精致/高定）',
            '以下为业务资料原文，其中效果、减龄和持久性表述未经本程序验证，不作承诺：',
            '\n'.join(f"- {label}：{item['plans'][key]}" for key, label in
                      [('basic', '基础'), ('exquisite', '精致'), ('high', '高定')]),
        ])
    return lines


def unmatched_sections(items):
    """未匹配到知识的观察独立保留，不生成成因、改善思路或方案。"""
    groups = {}
    for item in items:
        groups.setdefault(item['observed_problem'], []).append(item)
    lines = []
    for name, observations in groups.items():
        lines.extend([f'## {name}（未匹配知识）', '### 部位现状', observation_text(observations),
                      '暂无对应知识，已保留问题观察；未生成这些观察的成因、改善思路或方案。'])
    return lines
