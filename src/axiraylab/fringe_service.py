"""干涉资源导入与结果持久化；只有Service调用本模块写业务事实。"""
import asyncio
import base64
import hashlib
import io
import json
from pathlib import Path

import numpy as np

from axiraylab.algorithm_library import execution_chain
from axiraylab.backend_contracts import FringeCompute, FringeResult
from axiraylab.backends import BackendStore
from axiraylab.compute.fringe import example_image, read_image
from axiraylab.contracts import Job, canonical, content_hash, new_id

ARRAY_NAMES = {'intensity', 'spectrum', 'sideband', 'wrapped_rad', 'phase_rad', 'opd_m',
               'corrected_m', 'residual_m', 'mask'}


def modules(service):
    config = BackendStore(service.settings().paths).read()
    online = service.online_store().describe()
    rows = []
    for spec, _ in service.backend_registry.adapters.values():
        state = 'READY'
        if spec.id == 'online-api':
            state = 'CONFIGURED' if online['key_saved'] else 'NOT_CONFIGURED'
        if spec.id == 'qwen-local':
            state = service.runtime.status['state'] if service.runtime else 'MODEL_MISSING'
        if spec.id in config.disabled:
            state = 'DISABLED'
        rows.append(dict(spec.model_dump(mode='json'), state=state))
    return {'config': config.model_dump(mode='json'), 'modules': rows,
            'fallback': 'EXPLICIT_ONLY'}


async def dispatch(service, method, params, request):
    store = service.store
    if method in ('fringe.import', 'fringe.example'):
        if method == 'fringe.example':
            raw, name, origin = example_image(), '合成载频条纹.png', 'REFERENCE_EXAMPLE'
        else:
            path = Path(params.path)
            with path.open('rb') as stream:
                raw = stream.read(32*1024*1024+1)
            name, origin = path.name, 'MEASURED'
        image = read_image(raw)
        ref = store.put_json({'format': 'fringe-image/1.0', 'name': name, 'origin': origin,
                              'sha256': hashlib.sha256(raw).hexdigest(),
                              'content_base64': base64.b64encode(raw).decode('ascii')})
        value = {'image_ref': ref.model_dump(mode='json'), 'name': name, 'origin': origin,
                 'shape': list(image.shape), 'preview': image[::max(1, image.shape[0]//96),
                                                             ::max(1, image.shape[1]//96)].tolist()}
        with store.db:
            store.event('FRINGE_IMPORTED', {k: v for k, v in value.items() if k != 'preview'})
        return value
    if method == 'fringe.history':
        return {'results': [event['payload'] for row in store.db.execute('SELECT payload FROM events ORDER BY seq DESC')
                            if (event := json.loads(row[0]))['kind'] == 'FRINGE_RESULT'][:100]}
    if method == 'fringe.view':
        result = service.registered_json(params.result_ref)['calculation']
        if result.get('backend_id') != 'fft-carrier':
            raise ValueError('E_FRINGE_RESULT')
        previews = {}
        for name, raw_ref in result['resources'].items():
            ref = store.ref(raw_ref['hash'])
            if ref.model_dump(mode='json') != raw_ref:
                raise ValueError('E_RESOURCE_REFERENCE')
            array = np.load(io.BytesIO(store.read(ref).split(b'\n', 1)[1]), allow_pickle=False)
            previews[name] = array[::max(1, (array.shape[0]+95)//96),
                                   ::max(1, (array.shape[1]+95)//96)].tolist()
        return {'calculation': result, 'previews': previews}
    if method == 'fringe.explain':
        value = service.registered_json(params.result_ref)['calculation']
        if value.get('backend_id') != 'fft-carrier':
            raise ValueError('E_FRINGE_RESULT')
        if service.model_busy:
            raise ValueError('E_MODEL_BUSY')
        config = BackendStore(service.settings().paths).read()
        provider = service.backend_registry.resolve(config.analysis_backend, 'analysis.chat', config)
        model = service.model_for(provider)
        # 用户显式点击解释后，只发送指标摘要，不发送图片、路径或项目内容。
        evidence = {k: value[k] for k in ('metrics', 'zernike', 'reference', 'origin', 'suggestions')}
        service.model_busy = True
        try:
            reply = await asyncio.to_thread(model.chat, [{'role': 'user', 'content':
                '依据以下真实计算摘要，用不超过150字中文解释误差和下一步检查建议。不要展开长篇推理，不要编造加工量或声称唯一定位元件。'+
                canonical(evidence).decode()}])
            with store.db:
                store.event('FRINGE_EXPLANATION', {'result_ref': params.result_ref.model_dump(mode='json'),
                                                  'provider': provider, 'reply': reply})
            return {'reply': reply, 'provider': provider}
        finally:
            service.model_busy = False
    config = BackendStore(service.settings().paths).read()
    adapter = service.backend_registry.resolve(config.fringe_backend, 'fringe.solve', config)
    if adapter != 'fringe.solve':
        raise ValueError('E_BACKEND_ADAPTER: 该计算适配器尚未安装')
    service.revision_gate(request.expected_revision)
    old = store.cached(request.request_id, content_hash(request))
    if old:
        return old
    image = service.registered_json(params.image_ref)
    if image.get('format') != 'fringe-image/1.0':
        raise ValueError('E_IMAGE_RESOURCE')
    raw = base64.b64decode(image['content_base64'], validate=True)
    if hashlib.sha256(raw).hexdigest() != image['sha256']:
        raise ValueError('E_IMAGE_HASH')
    directory = store.path/'cache'/new_id('FRINGE')
    directory.mkdir()
    (directory/'input.img').write_bytes(raw)
    compute = FringeCompute(image_path=str(directory/'input.img'), image_sha256=image['sha256'],
                            origin=image['origin'], settings=params.settings, output_directory=str(directory))
    job = Job(id=new_id('JOB'), request_id=request.request_id,
              snapshot_id=store.project().snapshot.id, state='QUEUED')
    response = {'job_id': job.id, 'status': 'ACCEPTED'}
    with store.db:
        store.set_job(job.model_dump(mode='json'))
        store.db.execute('INSERT INTO requests VALUES(?,?,?)',
                         (request.request_id, content_hash(request), canonical(response).decode()))
        store.event('FRINGE_STARTED', {'job_id': job.id, 'image_ref': params.image_ref.model_dump(mode='json'),
                                     'request': params.model_dump(mode='json')})
    service.tasks[job.id] = asyncio.create_task(service._compute(job, compute, service.dependency_hash()))
    return response


def import_result(service, value, request, job_id):
    directory = Path(request.output_directory).resolve()
    if set(value['arrays']) != ARRAY_NAMES:
        raise ValueError('E_FRINGE_RESOURCES')
    summary = FringeResult.model_validate_json(canonical(value['summary'])).model_dump(mode='json')
    if summary['algorithms'] != [step.model_dump(mode='json') for step in execution_chain(request.settings)]:
        raise ValueError('E_ALGORITHM_IDENTITY: 计算算法记录与请求不一致')
    if (summary['image_sha256'] != request.image_sha256 or summary['settings'] != request.settings.model_dump(mode='json')
            or summary['backend_id'] != 'fft-carrier' or summary['origin'] != request.origin):
        raise ValueError('E_FRINGE_IDENTITY')
    resources = {}
    shape = None
    for name, digest in value['arrays'].items():
        path = directory/(name+'.npy')
        if path.is_symlink() or path.resolve().parent != directory or path.stat().st_size > 34*1024*1024:
            raise ValueError('E_FRINGE_RESOURCE_PATH')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('E_FRINGE_RESOURCE_HASH')
        array = np.load(io.BytesIO(raw), allow_pickle=False)
        if array.dtype != np.dtype('<f8') or array.ndim != 2 or max(array.shape) > 2048:
            raise ValueError('E_FRINGE_RESOURCE_TYPE')
        shape = shape or array.shape
        if array.shape != shape:
            raise ValueError('E_FRINGE_RESOURCE_SHAPE')
        unit = 'm' if name.endswith('_m') else ('rad' if name.endswith('_rad') else '1')
        resources[name] = service.store.put_array(array, unit, 'FRINGE_PUPIL', ('y', 'x'), job_id).model_dump(mode='json')
    started = next(json.loads(row[0])['payload'] for row in service.store.db.execute(
        'SELECT payload FROM events ORDER BY seq DESC')
        if json.loads(row[0])['kind'] == 'FRINGE_STARTED' and json.loads(row[0])['payload']['job_id'] == job_id)
    return dict(summary, resources=resources, image_ref=started['image_ref'])
