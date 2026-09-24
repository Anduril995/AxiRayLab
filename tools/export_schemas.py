"""从Pydantic导出生产Schema；--check仅检查漂移。"""
import argparse
import json
from pathlib import Path

from axiraylab import (
    agent,
    algorithm_contracts,
    backend_contracts,
    chat_history,
    config,
    contracts,
    design_contracts,
    integration_contracts,
    measurement_contracts,
    online,
    optical_contracts,
    process_contracts,
    runtime,
)

root = Path(__file__).resolve().parents[1] / 'schemas'
parser = argparse.ArgumentParser()
parser.add_argument('--check', action='store_true')
args = parser.parse_args()
root.mkdir(exist_ok=True)
schemas = {name: item.model_json_schema() for name, item in vars(contracts).items()
           if isinstance(item, type) and issubclass(item, contracts.Contract)}
for module in (algorithm_contracts, backend_contracts, agent, config, design_contracts, integration_contracts, measurement_contracts, optical_contracts, process_contracts, runtime, online, chat_history):
    schemas.update({name:item.model_json_schema() for name,item in vars(module).items()
                    if isinstance(item,type) and issubclass(item,contracts.Contract)})
schemas['AgentAction'] = contracts.action_adapter.json_schema()
for name, schema in schemas.items():
    schema['$schema'] = 'https://json-schema.org/draft/2020-12/schema'
    path = root / f'{name}.schema.json'
    if args.check:
        if not path.exists() or json.loads(path.read_text(encoding='utf-8')) != schema:
            raise SystemExit(f'Schema drift: {name}')
    else:
        path.write_text(json.dumps(schema, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
print(f'{len(schemas)} schemas checked' if args.check else f'{len(schemas)} schemas exported')
