"""命令行与桌面复用同一个Service及Compute链路。"""
import argparse
import json
from pathlib import Path

from axiraylab.client import Client


def reference_workflow(client, path):
    client.call('project.create', {'path':str(path), 'name':'Reference fold mirror'})
    baseline = client.run('optics.trace', revision=0)
    edit = client.call('model.propose_patch', {'beta_rad':20e-6}, revision=0)
    approval = client.call('proposal.approve', {'proposal_id':edit['id']}, revision=0)
    client.call('project.commit_patch', {'approval_id':approval['id']}, revision=0)
    changed = client.run('optics.trace', revision=1)
    result = client.run('compensation.solve', revision=1)
    approval = client.call('proposal.approve', {'proposal_id':result['proposal_id']}, revision=1)
    commit = client.call('project.commit_patch', {'approval_id':approval['id']}, revision=1)
    client.call('project.save')
    client.call('project.close')
    reopened = client.call('project.open', {'path':str(path)})
    return {'baseline':baseline, 'changed':changed, 'compensation':result, 'commit':commit, 'reopened':reopened}


def system_workflow(client, path):
    client.call('project.create_system', {'path': str(path)})
    baseline = client.run('system.trace', {'channel_id': 'CH1550'}, revision=0)
    proposal = client.call('system.frame_patch', {'frame_id': 'DET_FRAME', 'translation_local_m': [0., 0., .001]}, revision=0)
    approval = client.call('proposal.approve', {'proposal_id': proposal['id']}, revision=0)
    client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
    analysis = client.run('system.evaluate', {'channel_id': 'CH1550'}, revision=1)
    client.call('project.save')
    client.call('project.close')
    reopened = client.call('project.open', {'path': str(path)})
    return {'baseline': baseline, 'analysis': analysis, 'reopened': reopened}


def design_workflow(client, path):
    from axiraylab.design_examples import reference_design
    from axiraylab.optical_contracts import OpticalSystem
    context = client.call('project.create_system', {'path': str(path)})
    system = OpticalSystem.model_validate_json(json.dumps(context['project']['snapshot']))
    request = reference_design(system).model_dump(mode='json')
    result = client.run('design.optimize', request, revision=0)
    if not result['proposal_id']:
        raise RuntimeError('E_DESIGN_SMOKE_NO_CANDIDATE')
    approval = client.call('proposal.approve', {'proposal_id': result['proposal_id']}, revision=0)
    client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
    client.call('project.save')
    client.call('project.close')
    reopened = client.call('project.open', {'path': str(path)})
    trace = client.run('system.trace', {'channel_id': 'CH1550', 'samples': 32}, revision=1)
    return {'design': result, 'request': request, 'reopened': reopened, 'trace': trace}


def run_with_ref(client, method, params, revision):
    accepted = client.call(method, params, revision=revision)
    if 'job_id' not in accepted:
        return {'calculation': accepted, 'proposal_id': None}
    job = client.wait_job(accepted['job_id'])
    if job['state'] != 'SUCCEEDED':
        raise RuntimeError(job.get('error') or job['state'])
    return dict(client.call('artifact.get', {'ref': job['result']}), result_ref=job['result'])


def compensate_workflow(client, path):
    from axiraylab.contracts import ArtifactRef
    from axiraylab.measurement_examples import reference_compensate, reference_estimate
    client.call('project.create_compensation', {'path': str(path)})
    measurement = client.call('measurement.reference', revision=0)
    request = reference_estimate(ArtifactRef.model_validate_json(json.dumps(measurement['ref'])))
    estimated = run_with_ref(client, 'state.estimate', request.model_dump(mode='json'), 0)
    request = reference_compensate(ArtifactRef.model_validate_json(json.dumps(estimated['result_ref'])))
    result = run_with_ref(client, 'compensate.solve', request.model_dump(mode='json'), 0)
    if not result['proposal_id']:
        raise RuntimeError('E_COMPENSATE_DEMO_NO_CANDIDATE')
    approval = client.call('proposal.approve', {'proposal_id': result['proposal_id']}, revision=0)
    client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
    client.call('project.save')
    client.call('project.close')
    reopened = client.call('project.open', {'path': str(path)})
    trace = client.run('system.trace', {'channel_id': 'CH1550', 'samples': 64}, revision=1)
    return {'measurement': measurement, 'estimate': estimated, 'compensate': result,
            'reopened': reopened, 'trace': trace, 'request': request.model_dump(mode='json')}


def integration_workflow(client, path):
    """显式参考验收，许可确认仅针对函数内生成的自有测试文字。"""
    result = compensate_workflow(client, path)
    source = Path(path)/'imports'/'p6-reference.md'
    source.write_text('# 参考资料\n\n支撑去除需要人工审核，system.trace提供真实追迹。\n\n'
                      '合成测量不代表实物工艺资格。', encoding='utf-8')
    preview = client.call('knowledge.preview', {'path': str(source)})
    asset = client.call('knowledge.import', {'path': str(source), 'expected_sha256': preview['sha256'],
        'title': 'P6合成参考说明', 'upstream_owner': 'AxiRayLab reference fixture',
        'source_uri': 'fixture://p6-reference', 'upstream_revision': '1'}, revision=1)
    assert not client.call('knowledge.search', {'query': '支撑去除'})['hits']
    asset = client.call('knowledge.review', {'asset_id': asset['asset_id'], 'expected_asset_revision': 0,
        'decision': 'APPROVED', 'license_expression': 'PROJECT_REFERENCE',
        'license_text': '本验收函数生成的自有参考文字，可用于本地测试检索。',
        'review_notes': '自动验收仅批准自有参考文字，外部资料仍须人工复核。',
        'allowed_uses': ['LOCAL_RETRIEVAL']}, revision=1)
    search = client.call('knowledge.search', {'query': '支撑去除 system.trace'})
    assert search['hits']
    backup = client.call('project.backup', {'path': str(Path(path).with_name(Path(path).name+'-backup'))})
    client.call('project.close')
    reopened = client.call('project.open', {'path': backup['path']})
    assert reopened['project'] == result['reopened']['project']
    assert client.call('knowledge.search', {'query': '支撑去除 system.trace'}) == search
    result.update(knowledge=search, source_asset=asset, backup=backup,
                  report=client.call('project.report'), history=client.call('project.history'), reopened=reopened)
    return result


def main():
    parser = argparse.ArgumentParser(description='AxiRayLab reference development CLI')
    parser.add_argument('command', choices=['modules', 'fringe-demo', 'fringe', 'fringe-history', 'demo', 'trace', 'runtime', 'settings', 'configure',
                                           'system-demo', 'system-trace', 'system-wave', 'design',
                                           'design-checkpoint', 'design-resume', 'compensate-demo',
                                           'measurement-preview', 'measurement-import', 'estimate', 'compensate',
                                           'bond-fit', 'tif', 'remeasurement-compare', 'execution-record',
                                           'knowledge-preview', 'knowledge-import', 'knowledge-review',
                                           'knowledge-list', 'knowledge-search', 'history', 'report', 'backup', 'capabilities', 'integration-demo'])
    parser.add_argument('--query', help='中英文资料检索词')
    parser.add_argument('--destination', type=Path, help='新的备份目录；不覆盖已有目录')
    parser.add_argument('--sha256', help='测量预览得到的原文件SHA-256，确认导入时必须提供')
    parser.add_argument('--job', help='已保存的设计作业ID')
    parser.add_argument('--request', type=Path, help='Design请求JSON；未提供时采用明确参考定位任务')
    parser.add_argument('--project', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--project-directory', type=Path)
    parser.add_argument('--model-manifest', type=Path)
    parser.add_argument('--clear-model-manifest', action='store_true')
    parser.add_argument('--channel', default='CH1550')
    parser.add_argument('--samples', type=int, default=32)
    args = parser.parse_args()
    with Client() as client:
        if args.command == 'modules':
            result = client.call('backend.list')
        elif args.command in ('fringe-demo', 'fringe', 'fringe-history'):
            if args.project is None:
                parser.error('--project is required')
            context = client.call('project.create' if args.command == 'fringe-demo' else 'project.open',
                                  {'path': str(args.project.resolve())})
            if args.command == 'fringe-history':
                result = client.call('fringe.history')
            else:
                if args.command == 'fringe-demo':
                    imported = client.call('fringe.example')
                    params = {'image_ref': imported['image_ref']}
                else:
                    if args.request is None:
                        parser.error('--request JSON is required: image_path and settings')
                    params = json.loads(args.request.read_bytes())
                    imported = client.call('fringe.import', {'path': params.pop('image_path')})
                    params['image_ref'] = imported['image_ref']
                result = run_with_ref(client, 'fringe.solve', params, context['project']['active_revision'])
        elif args.command == 'integration-demo':
            if args.project is None:
                parser.error('--project is required (new directory)')
            result = integration_workflow(client, args.project)
        elif args.command == 'capabilities':
            result = client.call('application.capabilities')
        elif args.command.startswith('knowledge-') or args.command in ('history', 'report', 'backup'):
            if args.project is None:
                parser.error('--project is required')
            context = client.call('project.open', {'path': str(args.project)})
            revision = context['project']['active_revision']
            method = args.command.replace('knowledge-', 'knowledge.') if args.command.startswith('knowledge-') else 'project.'+args.command
            params = {}
            if args.command == 'knowledge-search':
                if not args.query:
                    parser.error('--query is required')
                params = {'query': args.query}
            elif args.command == 'backup':
                if args.destination is None:
                    parser.error('--destination is required')
                params = {'path': str(args.destination)}
            elif args.command in ('knowledge-preview', 'knowledge-import', 'knowledge-review'):
                if args.request is None:
                    parser.error('--request is required')
                params = {'path': str(args.request)} if args.command == 'knowledge-preview' else json.loads(args.request.read_bytes())
            result = client.call(method, params, revision)
        elif args.command == 'compensate-demo':
            if args.project is None:
                parser.error('--project is required')
            result = compensate_workflow(client, args.project)
        elif args.command in ('measurement-preview', 'measurement-import', 'estimate', 'compensate', 'bond-fit', 'tif',
                              'remeasurement-compare', 'execution-record'):
            if args.project is None or args.request is None:
                parser.error('--project and --request are required')
            context = client.call('project.open', {'path': str(args.project)})
            revision = context['project']['active_revision']
            if args.command.startswith('measurement-'):
                method = 'measurement.'+args.command.split('-')[1]
                parameters = {'path': str(args.request)}
                if args.command == 'measurement-import':
                    if not args.sha256:
                        parser.error('--sha256 from preview is required')
                    parameters['expected_sha256'] = args.sha256
                result = client.call(method, parameters, revision)
            else:
                method = {'estimate': 'state.estimate', 'compensate': 'compensate.solve',
                          'bond-fit': 'process.fit_bond', 'tif': 'process.solve_tif',
                          'remeasurement-compare': 'measurement.compare', 'execution-record': 'execution.record'}[args.command]
                result = run_with_ref(client, method, json.loads(args.request.read_bytes()), revision)
        elif args.command in ('design-checkpoint', 'design-resume'):
            if args.project is None or not args.job:
                parser.error('--project and --job are required')
            context = client.call('project.open', {'path': str(args.project)})
            if args.command == 'design-checkpoint':
                result = client.call('design.checkpoint', {'job_id': args.job})
            else:
                result = client.run('design.resume', {'job_id': args.job}, revision=context['project']['active_revision'])
        elif args.command == 'design':
            if args.project is None:
                parser.error('--project is required')
            context = client.call('project.open', {'path': str(args.project)})
            if args.request:
                parameters = json.loads(args.request.read_text(encoding='utf-8'))
            else:
                from axiraylab.design_examples import reference_design
                from axiraylab.optical_contracts import OpticalSystem
                parameters = reference_design(OpticalSystem.model_validate_json(json.dumps(context['project']['snapshot']))).model_dump(mode='json')
            result = client.run('design.optimize', parameters, revision=context['project']['active_revision'])
        elif args.command.startswith('system-'):
            if args.project is None:
                parser.error('--project is required')
            if args.command == 'system-demo':
                result = system_workflow(client, args.project)
            else:
                context = client.call('project.open', {'path': str(args.project)})
                result = client.run('system.evaluate' if args.command == 'system-wave' else 'system.trace',
                                    {'channel_id': args.channel, 'samples': args.samples},
                                    revision=context['project']['active_revision'])
        elif args.command in ('settings', 'configure'):
            result = client.call('settings.get')
            if args.command == 'configure':
                if args.model_manifest and args.clear_model_manifest:
                    parser.error('--model-manifest与--clear-model-manifest不能同时使用')
                current = result['settings']
                result = client.call('settings.save', {
                    'expected_revision': current['revision'],
                    'project_directory': str(args.project_directory.resolve()) if args.project_directory else current['project_directory'],
                    'model_manifest': None if args.clear_model_manifest else
                        (str(args.model_manifest.resolve()) if args.model_manifest else current['model_manifest']),
                })
        elif args.command == 'runtime':
            result = client.call('runtime.status')
        elif args.command == 'demo':
            if args.project is None:
                parser.error('--project is required (new directory)')
            result = reference_workflow(client, args.project)
        else:
            context = client.call('project.open', {'path':str(args.project)})
            result = client.run('optics.trace', revision=context['project']['active_revision'])
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    else:
        print(text)


if __name__ == '__main__':
    main()
