"""仅测试用户提供的本地模型清单，不下载或访问远程模型。"""
import argparse
import json

from axiraylab.runtime import ModelLauncher

parser=argparse.ArgumentParser()
parser.add_argument('--manifest',required=True)
args=parser.parse_args()
runtime=ModelLauncher()
try:
    status=runtime.load(args.manifest)
    print(json.dumps(status,ensure_ascii=False,indent=2))
    raise SystemExit(0 if status['smoke_passed'] else 1)
finally:
    runtime.close()
