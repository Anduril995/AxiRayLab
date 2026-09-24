"""固定清单只描述算法；代码入口由产品注册，不从文件执行脚本。"""
import json
from functools import lru_cache
from pathlib import Path

from axiraylab.algorithm_contracts import AlgorithmExecution, AlgorithmPipeline, AlgorithmSpec


@lru_cache(maxsize=1)
def catalogue():
    rows = json.loads((Path(__file__).parent/'assets/algorithms.json').read_text(encoding='utf-8'))
    specs = tuple(AlgorithmSpec.model_validate_json(json.dumps(row)) for row in rows)
    ids = [spec.id for spec in specs]
    if len(set(ids)) != len(ids) or {spec.id for spec in specs if spec.status == 'available'} != {
        'identity', 'gaussian', 'fft-carrier', 'unwrap-xy', 'unwrap-yx', 'zernike-six',
    }:
        raise ValueError('E_ALGORITHM_CATALOG: 清单与受控实现不一致')
    return specs


def execution_chain(settings):
    ids = (settings.pipeline.preprocess, 'fft-carrier', settings.pipeline.phase, 'zernike-six')
    specs = {spec.id: spec for spec in catalogue()}
    values = settings.model_dump()
    values.update(settings.pipeline.model_dump())
    return tuple(AlgorithmExecution(id=key, version=specs[key].version,
                 parameters={name: values[name] for name in specs[key].parameters}) for key in ids)


def selection(store):
    for row in store.db.execute('SELECT payload FROM events ORDER BY seq DESC'):
        event = json.loads(row[0])
        if event['kind'] == 'ALGORITHM_SELECTION':
            return event['payload']
    return {'revision': 0, 'pipeline': AlgorithmPipeline().model_dump(mode='json')}


def save_selection(store, update):
    current = selection(store)
    if current['revision'] != update.expected_revision:
        raise ValueError('E_ALGORITHM_REVISION: 配置已变更，请重新读取')
    value = {'revision': current['revision']+1, 'pipeline': update.pipeline.model_dump(mode='json')}
    with store.db:
        store.event('ALGORITHM_SELECTION', value)
    return value
