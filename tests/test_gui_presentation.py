"""显示文案独立于原始计算证据，保留来源、失败和不确定度信息。"""
from copy import deepcopy

from axiraylab.gui_presentation import details_json, summary_rows


def test_display_does_not_mutate_calculation_or_hide_failure():
    result = {'qualification': 'UNQUALIFIED_REFERENCE', 'work_order_allowed': False,
              'origin': 'REFERENCE_EXAMPLE', 'gate': 'NEEDS_MEASUREMENT', 'feasible': False,
              'covariance': None, 'diagnostics': ['E_REMEASUREMENT_REQUIRED',
              '未具备真实工艺资格；禁止制造工单、库存实物占用或机床执行'],
              'request': {'value': 1.2345678901234567}, 'candidate': {'work_order_allowed': False}}
    original = deepcopy(result)
    text = details_json(result)
    assert 'UNQUALIFIED_REFERENCE' not in text and '工单' not in text
    assert 'NEEDS_MEASUREMENT' in text and 'E_REMEASUREMENT_REQUIRED' in text
    assert '示例数据' in text and '1.2345678901234567' in text and 'null' in text
    assert result == original


def test_summary_retains_values_and_units():
    overview = {'rows': [{'name': '实物工单', 'value': False, 'unit': '', 'note': '参考计算，无制造资格'},
                        {'name': '来源', 'value': 'REFERENCE_EXAMPLE', 'unit': '', 'note': ''},
                        {'name': '参考可行', 'value': False, 'unit': '', 'note': ''},
                        {'name': '局部增量', 'value': [1e-6, None], 'unit': 'm', 'note': '候选预测，实际执行量未知'}]}
    original = deepcopy(overview)
    rows = summary_rows(overview)
    assert len(rows) == 3 and rows[0]['value'] == '示例数据'
    assert rows[1]['name'] == '求解可行' and rows[1]['value'] is False
    assert rows[2]['value'] == [1e-6, None] and rows[2]['unit'] == 'm'
    assert overview == original
