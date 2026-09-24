"""记录参考源、生产适配与修改；不修改原参考包。"""
import hashlib
import json
from pathlib import Path

root=Path(__file__).resolve().parents[1]
source=root/'OLM_Agent_开发交接包/reference_impl/numerics.py'
mapping={'source':str(source.relative_to(root)), 'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
         'target':'src/axiraylab/compute/numerics.py',
         'modifications':['增加归一化支撑矩阵条件数上限1e8；不改变原黄金容差', '格式化及导入整理'],
         'regression':['原44项在独立原包重跑','tests/test_optical.py独立解析/支撑/枢轴对照'],
         'rights':'包README允许本项目修改、嵌入和扩展；第三方依赖遵循各自许可',
         'other_adaptation':{'contracts.py':'沿用严格Pydantic及动作kind/单位语义，补生产对象；Schema版本1.0',
                             'runtime_policy.py':'候选策略参考；新增独立实际探测/加载/回退，未验证真实模型',
                             'domain_schema.sql':'参照事实分层重建开发v1表，不迁移不存在的生产历史'}}
(root/'docs/SOURCE_MAP.json').write_text(json.dumps(mapping,ensure_ascii=False,indent=2),encoding='utf-8')
print('Source map written')
