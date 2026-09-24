"""汇总实际二进制/依赖与能力；无权重包明确标开发版。"""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import platform
import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--dist', type=Path, default=root/'dist/AxiRayLab')
parser.add_argument('--evidence', type=Path, default=root/'docs/evidence/foundation')
parser.add_argument('--gui-evidence', type=Path, default=root/'docs/evidence/gui-portable')
parser.add_argument('--archive', type=Path, default=root/'dist/AxiRayLab-1.0.0-development-win-x64')
parser.add_argument('--report', action='append')
parser.add_argument('--profile', choices=['foundation', 'phase2', 'phase3', 'phase4', 'phase5', 'phase6'], default='foundation')
args = parser.parse_args()
dist = args.dist.resolve()
if (dist/'userdata').exists() or (dist/'portable.flag').exists():
    raise SystemExit('发行目录含用户数据或portable.flag，拒绝打包；请使用干净构建目录')
licenses = dist/'licenses'
licenses.mkdir(exist_ok=True)
packages=[]
for d in metadata.distributions():
    name=d.metadata['Name']
    packages.append({'name':name,'version':d.version,'license':d.metadata.get('License-Expression') or d.metadata.get('License')})
    for f in d.files or []:
        if any(s in str(f).lower() for s in ('license','copying','notice')) and 'dist-info' in str(f):
            source=Path(d.locate_file(f))
            if source.is_file():
                target=licenses/name/Path(str(f)).name
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,target)
(dist/'DEPENDENCIES.json').write_text(json.dumps(packages,ensure_ascii=False,indent=2),encoding='utf-8')
lock={'application':'AxiRayLab 1.0.0','qualification':'DEVELOPMENT_REFERENCE_ONLY','python':platform.python_version(),
      'profile':args.profile,
      'platform':platform.platform(),'dependency_lock_sha256':hashlib.sha256((root/'uv.lock').read_bytes()).hexdigest(),
      'model_included':False,'real_model_tested':False,'clean_machine_tested':False,
      'executables':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in dist.glob('*.exe')}}
lock['application_commit']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
lock['working_tree_dirty']=bool(subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip())
lock['source_sha256']={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in sorted((root/'src').rglob('*.py'))}
report_names = args.report or (['acceptance.xml','portable.log'] if (args.evidence/'acceptance.xml').exists() else
    ['acceptance-final.xml','reference-python312.xml','portable-final.log'])
lock['test_report_refs']=['diagnostics/'+name for name in report_names]
diagnostics=dist/'diagnostics'
diagnostics.mkdir(exist_ok=True)
if args.profile in ('phase3', 'phase4', 'phase5', 'phase6'):
    examples = dist/'examples'
    examples.mkdir(exist_ok=True)
    for path in (root/'examples').glob('neutral_*.json'):
        shutil.copy2(path, examples/path.name)
    if args.profile in ('phase4', 'phase5', 'phase6'):
        for path in (root/'examples').glob('design_*.json'):
            shutil.copy2(path, examples/path.name)
    if args.profile in ('phase5', 'phase6'):
        for path in (root/'examples').glob('p5_*.json'):
            shutil.copy2(path, examples/path.name)
        shutil.copy2(root/'examples/P5_README.md', examples/'P5_README.md')
    if args.profile == 'phase6':
        from axiraylab.evidence import capabilities
        shutil.copy2(root/'examples/p6_knowledge_reference.md', examples/'p6_knowledge_reference.md')
        guide = dist/'docs'
        guide.mkdir(exist_ok=True)
        for name in ('USER_GUIDE.md', 'FUTURE_RESOURCES.md', 'PHASE6.md', 'VALIDATION_MATRIX.md'):
            shutil.copy2(root/'docs'/name, guide/name)
        reserved = dist/'schemas'
        reserved.mkdir(exist_ok=True)
        for name in ('ModelManifest', 'DatasetManifest', 'DatasetEntity', 'SourceAsset'):
            shutil.copy2(root/'schemas'/(name+'.schema.json'), reserved/(name+'.schema.json'))
        (dist/'CAPABILITIES.json').write_text(json.dumps(capabilities(), ensure_ascii=False, indent=2), encoding='utf-8')
        rights = {'status': 'DEVELOPMENT_REFERENCE_ONLY', 'customer_data_included': False, 'weights_included': False,
            'third_party_documents_included': False, 'training_dataset_included': False,
            'examples': [{'file': p.relative_to(dist).as_posix(), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                          'provenance': 'PROJECT_AUTHORED_REFERENCE', 'physical_qualification': False} for p in examples.iterdir() if p.is_file()],
            'qt_distribution_review': 'PENDING_SPECIALIST_REVIEW', 'commercial_release': False}
        (dist/'DATA_RIGHTS.json').write_text(json.dumps(rights, ensure_ascii=False, indent=2), encoding='utf-8')
        sbom = {'format': 'AXIRAYLAB_DEVELOPMENT_INVENTORY_V1', 'package_scope': 'LOCKED_BUILD_ENVIRONMENT',
                'packages': packages, 'shipped_file_hashes': 'manifest.sha256',
                'notice': '环境包清单与实际发行文件清单分别记录；许可文本见licenses，商业发行审查未完成'}
        (dist/'SBOM.json').write_text(json.dumps(sbom, ensure_ascii=False, indent=2), encoding='utf-8')
        lock.update(commercial_release=False, qualification_state='NOT_RELEASED',
                    model_resources='NOT_CONFIGURED', dataset_resources='NOT_CONFIGURED', gpu_validation='UNTESTED')
for name in report_names:
    shutil.copy2(args.evidence/name,diagnostics/name)
shutil.copy2(args.gui_evidence/'gui.png',diagnostics/'gui.png')
if args.profile == 'phase6':
    for name in ('compensate.png', 'knowledge.png'):
        shutil.copy2(args.gui_evidence/name, diagnostics/name)
(dist/'release-lock.json').write_text(json.dumps(lock,ensure_ascii=False,indent=2),encoding='utf-8')
description = 'File > 新建通用光路，然后在通用光路/波动页计算；JSON导入生成审核提案。\n含真实Optiland顺序追迹、Prysm几何出瞳后的标量传播/耦合、用户设置；旧单镜参考链保留。\n' if args.profile in ('phase3', 'phase4', 'phase5', 'phase6') else 'File > New reference创建参考项目，执行真实Optiland平面计算、审核提交、保存重开。\n'
if args.profile in ('phase4', 'phase5', 'phase6'):
    description += 'Design / 公差页载入参考任务或导入请求，运行约束优化后审核保存；检查点支持保留候选再启动。\n'
if args.profile in ('phase5', 'phase6'):
    description += 'Compensate / 实测页新建修配参考，生成显式合成量测，估计与补偿后人工审核保存。\n含标量测量预览确认导入、有限工艺参考和实际动作/复测记录；模板说明见examples/P5_README.md。\n'
if args.profile == 'phase6':
    description += '知识 / 证据页提供资料权利复核、中英文稀疏检索、项目报告和验证备份；查看docs/USER_GUIDE.md。\n模型、数据集和GPU预留说明见docs/FUTURE_RESOURCES.md；NOT_RELEASED为开发资格，未取得商业发行/客户实物资格。\n'
(dist/'README_中文.txt').write_text('AxiRayLab '+args.profile+' 开发便携包\n双击 AxiRayLab.exe。\n'+description+
    '未附Qwen权重/llama；手动光学可用，REPLAY_TEST为测试回放。不具备实物制造资格。\n默认写入LOCALAPPDATA/AxiRayLab；用户显式创建portable.flag且userdata可写时启用便携数据目录。\n第三方告知见licenses及DEPENDENCIES.json。\n',encoding='utf-8')
manifest=[]
for path in sorted(dist.rglob('*')):
    if path.is_file() and path.name!='manifest.sha256':
        manifest.append(hashlib.sha256(path.read_bytes()).hexdigest()+'  '+path.relative_to(dist).as_posix())
(dist/'manifest.sha256').write_text('\n'.join(manifest)+'\n',encoding='utf-8')
shutil.make_archive(str(args.archive),'zip',dist.parent,dist.name)
print(json.dumps(lock,indent=2))
