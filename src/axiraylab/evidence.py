"""只读项目证据和能力摘要；不将参考预测提升为工艺资格。"""
import json


def capabilities(runtime=None):
    model = dict(runtime.status) if runtime else {'state': 'MODEL_MISSING', 'loaded': False, 'smoke_passed': False}
    return {'qualification': 'DEVELOPMENT_REFERENCE_ONLY', 'commercial_release': False,
        'review_mode': 'SINGLE_USER_REVIEW', 'model': model,
        'features': [
            {'id': 'optics', 'state': 'REFERENCE_AVAILABLE', 'detail': 'Optiland/Prysm有限域，沿用原数值合同'},
            {'id': 'design_compensate', 'state': 'REFERENCE_AVAILABLE', 'detail': '固定拓扑/受限单元件；人工审核'},
            {'id': 'knowledge', 'state': 'SPARSE_ONLY', 'detail': '项目内批准TXT/MD，中英文FTS5；无向量模型'},
            {'id': 'qwen', 'state': model['state'], 'detail': 'Qwen3.5-9B及独立llama.cpp须配置本地清单'},
            {'id': 'gpu', 'state': 'UNVALIDATED', 'detail': '保留CUDA/Vulkan/CPU候选；探测不等于推理验证'},
            {'id': 'embedding', 'state': 'NOT_CONFIGURED', 'detail': '预留multilingual-e5-small ONNX CPU，未下载/验证'},
            {'id': 'datasets', 'state': 'NOT_CONFIGURED', 'detail': '保留实体隔离Schema；无训练数据导入或微调'},
            {'id': 'manufacturing', 'state': 'DISABLED', 'detail': '无实物资格和机床执行，TIF未回灌整光路'},
            {'id': 'clean_machine', 'state': 'UNTESTED', 'detail': '当前开发机测试不能替代客户干净机/试点'},
        ]}


def history(store, params):
    rows = store.db.execute('SELECT seq,payload,event_hash FROM events WHERE seq<? ORDER BY seq DESC LIMIT ?',
        (params.before_seq or 9223372036854775807, params.limit)).fetchall()
    events = []
    for row in rows:
        item = json.loads(row['payload'])
        # 历史列表只提供业务摘要与引用，不把长文档或模型提示扩散至响应。
        payload = item['payload']
        keys = ('job_id', 'proposal_id', 'revision', 'id', 'asset_id', 'review_status', 'origin',
                'operation', 'record_ref', 'ref', 'result_ref', 'actor', 'observed_at')
        events.append({'seq': row['seq'], 'kind': item['kind'], 'time': item['time'],
                       'event_hash': row['event_hash'], 'summary': {k: payload[k] for k in keys if k in payload}})
    return {'events': events, 'next_before_seq': rows[-1]['seq'] if len(rows) == params.limit else None}


def describe_result(value):
    calc = value.get('calculation', value)
    kind = calc.get('kind', 'BOND_MODEL' if 'coefficients' in calc else 'OTHER')
    rows = []
    def row(name, v, unit='', note=''):
        rows.append({'name': name, 'value': v, 'unit': unit, 'note': note})
    request = calc.get('request', {})
    origin = calc.get('origin', request.get('origin', request.get('action', {}).get('origin')))
    row('来源', origin if origin is not None else '摘要未提供；请查看原始记录')
    row('状态', calc.get('gate', calc.get('solver_status', calc.get('accepted', 'INCONCLUSIVE'))))
    row('实物工单', False, note='参考计算，无制造资格')
    if kind == 'STATE_ESTIMATE':
        row('仅测量信息秩', calc['algebraic_rank'])
        for i, variable in enumerate(calc['request']['variables']):
            row(variable['id'], calc['state_values'][i], variable['unit'], variable['role'])
            row(variable['id']+' 标准差', calc['standard_deviations_si'][i], variable['unit'], 'null表示不可辨识')
        row('补测建议数', len(calc['measurement_plans']))
        row('估计解释', '模型预测；未登记的自由度保持固定')
    elif kind == 'COMPENSATE_RESULT':
        row('参考可行', calc['feasible'])
        row('对象', calc['request']['action']['element_id'])
        row('动作族', calc['request']['action']['family'])
        row('局部增量', calc['pose_delta'], '[m,m,m,rad,rad,rad]', '候选预测，实际执行量未知')
        row('支撑去除', calc['support_removal_m'], 'm')
        row('垫片序列号', calc['shim_serials'])
        row('最坏归一化余量', calc['worst_case_margin'], note='有限相关样本，不代表置信率')
    elif kind == 'TIF_REFERENCE':
        row('参考可行', calc['feasible'])
        row('驻留时间', calc['dwell_s'], 's')
        row('材料去除', calc['removal_m'], 'm')
        row('剩余误差', calc['residual_m'], 'm', '未回灌完整光路')
    elif kind == 'BOND_MODEL':
        row('固定模型资格', calc['accepted'], note='仅通过声明域内参考留出实体检查')
        row('批次', calc['batch_id'])
        row('过程噪声已分离', calc['process_covariance'] is not None)
    elif kind == 'REMEASUREMENT_COMPARISON':
        row('差值', calc['delta_si'], 'SI')
        row('标准差', calc['standard_deviations_si'], 'SI', '未给跨次协方差时保持null')
    elif kind == 'EXECUTION_RECORD':
        row('实际量已知', calc['actual_pose_known'])
        row('必须复测', calc['remeasurement_required'])
    return {'kind': kind, 'rows': rows, 'diagnostics': calc.get('diagnostics', [])}


def report(store, runtime=None):
    from axiraylab.knowledge import Knowledge
    project = store.project()
    jobs = [json.loads(r[0]) for r in store.db.execute('SELECT json FROM jobs ORDER BY rowid DESC LIMIT 50')]
    assets = list(Knowledge(store).assets().values())
    return {'project_id': project.id, 'project_name': project.name, 'active_revision': project.active_revision,
            'snapshot_id': project.snapshot.id, 'origin': project.snapshot.origin,
            'capabilities': capabilities(runtime), 'recent_jobs': [
                {k: job.get(k) for k in ('id', 'state', 'operation', 'result', 'error')} for job in jobs],
            'sources': [{k: a.model_dump(mode='json')[k] for k in ('asset_id', 'title', 'sha256',
                'scope', 'license_expression', 'review_status', 'allowed_uses', 'reviewer', 'reviewed_at')} for a in assets],
            'notice': '报告为项目证据清单，不构成客户试点/实物验收；不含知识正文或运行时密钥'}
