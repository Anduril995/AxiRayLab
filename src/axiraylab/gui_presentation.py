"""面向用户的结果措辞；仅生成显示副本，原始证据和业务判定不变。"""
import json

_INTERNAL_FIELDS = {'qualification', 'commercial_release', 'work_order_allowed',
                    'manufacturing_qualified', 'qualification_state', 'reference_only'}
_LABELS = {'参考可行': '求解可行', '固定模型资格': '固定模型验证',
           'REFERENCE_REVIEW_READY': '待审核', 'REFERENCE_EXAMPLE': '示例数据',
           'REFERENCE_AVAILABLE': 'AVAILABLE'}
_NOTICES = {
    '未具备真实工艺资格；禁止制造工单、库存实物占用或机床执行': '',
    '尚未将结果回灌全部光路；仅参考TIF建议，禁止加工工单和机床执行': 'TIF结果尚未回灌完整光路',
    '报告为项目证据清单，不构成客户试点/实物验收；不含知识正文或运行时密钥': '项目证据清单',
    '无实物资格和机床执行，TIF未回灌整光路': '机床执行未接入；TIF结果尚未回灌完整光路',
    '仅通过声明域内参考留出实体检查': '声明域内留出实体验证',
    '有限相关样本，不代表置信率': '基于所选相关场景样本',
    '候选预测，实际执行量未知': '候选预测值',
    '有限相关高斯参考场景，不代表统计置信或所有工况；过程与估计误差假定独立': '相关高斯场景采样；过程与估计误差假定独立',
    '有限参考场景不代表统计置信或全部工况；种子为输入场景集的来源标签，未自动生成分布': '按输入场景集计算；种子用于标记场景来源',
    '保留CUDA/Vulkan/CPU候选；探测不等于推理验证': 'CUDA / Vulkan / CPU候选配置',
    '当前开发机测试不能替代客户干净机/试点': '运行环境测试待执行',
}


def display_value(value):
    if isinstance(value, str):
        return _NOTICES.get(value, _LABELS.get(value, value))
    return value


def display_payload(value):
    if isinstance(value, dict):
        return {key: display_payload(item) for key, item in value.items() if key not in _INTERNAL_FIELDS}
    if isinstance(value, (list, tuple)):
        return [display_payload(item) for item in value if not isinstance(item, str) or _NOTICES.get(item, item)]
    return display_value(value)


def details_json(value):
    return json.dumps(display_payload(value), ensure_ascii=False, indent=2)


def summary_rows(overview):
    return [{key: display_value(value) for key, value in row.items()}
            for row in overview['rows'] if row['name'] != '实物工单']
