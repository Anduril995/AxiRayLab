import asyncio
import json
import os

import httpx
import pytest
from pydantic import SecretStr

from axiraylab.config import resolve_user_paths
from axiraylab.contracts import Request
from axiraylab.online import ChatRequest, OnlineConfig, OnlineModel, OnlineStore, OnlineUpdate
from axiraylab.service import Service


def packet(**kwargs):
    return OnlineConfig(**kwargs)


@pytest.mark.parametrize('protocol', ['ANTHROPIC', 'OPENAI'])
def test_protocols_context_endpoint_and_secret(protocol):
    def respond(req):
        data = json.loads(req.content)
        assert str(req.url).startswith('https://api.example/v1/')
        assert '/v1/v1/' not in str(req.url)
        assert req.headers['authorization'] == 'Bearer test-secret'
        assert data['messages'][-1]['content'] == '继续'
        if protocol == 'ANTHROPIC':
            assert req.url.path == '/v1/messages' and data['system']
            assert req.headers['x-api-key'] == 'test-secret'
            return httpx.Response(200, json={'content': [{'type': 'text', 'text': '回答 test-secret'}]})
        assert req.url.path == '/v1/chat/completions'
        assert data['messages'][0]['role'] == 'system'
        return httpx.Response(200, json={'choices': [{'message': {'content': '回答 test-secret'}}]})
    model = OnlineModel(packet(base_url='https://api.example/v1', protocol=protocol), 'test-secret',
                        httpx.MockTransport(respond))
    reply = model.chat([{'role': 'user', 'content': '前文'}, {'role': 'assistant', 'content': '已读'},
                        {'role': 'user', 'content': '继续'}])
    assert reply['provider'] == 'ONLINE_API' and 'test-secret' not in str(reply)


@pytest.mark.parametrize('status', [301, 401, 403, 404, 429, 500])
def test_http_failure_does_not_echo_secret_or_retry(status):
    requests = []
    def respond(req):
        requests.append(req)
        return httpx.Response(status, headers={'Location': 'https://elsewhere.example'}, text='secret-key')
    model = OnlineModel(packet(), 'secret-key', httpx.MockTransport(respond))
    with pytest.raises(ValueError, match=f'E_API_HTTP_{status}') as error:
        model.chat([{'role': 'user', 'content': 'hi'}])
    assert 'secret-key' not in str(error.value) and len(requests) == 1


@pytest.mark.parametrize('body,code', [
    ({'content': []}, 'E_API_EMPTY'),
    ({'content': [], 'stop_reason': 'max_tokens'}, 'E_API_TOKENS'),
    ({'other': 'value'}, 'E_API_RESPONSE'),
])
def test_bad_responses(body, code):
    model = OnlineModel(packet(), 'secret', httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ValueError, match=code):
        model.chat([{'role': 'user', 'content': 'hi'}])


def test_network_timeout_and_response_limit():
    def timeout(req):
        raise httpx.ReadTimeout('secret-key')
    with pytest.raises(ValueError, match='E_API_TIMEOUT'):
        OnlineModel(packet(), 'secret-key', httpx.MockTransport(timeout)).chat([])
    with pytest.raises(ValueError, match='E_API_RESPONSE'):
        OnlineModel(packet(), 'secret-key', httpx.MockTransport(
            lambda r: httpx.Response(200, content=b'x' * (512 * 1024 + 1)))).chat([])


@pytest.mark.parametrize('protocol', ['ANTHROPIC', 'OPENAI'])
def test_tool_action_contract(protocol):
    action = {'kind': 'call_tool', 'tool_name': 'optics.trace', 'arguments': {}}
    def respond(req):
        body = json.loads(req.content)
        assert body['tools'] and body['tool_choice']
        if protocol == 'ANTHROPIC':
            return httpx.Response(200, json={'content': [{'type': 'tool_use', 'name': 'submit_action',
                                                         'input': {'action': action}}]})
        return httpx.Response(200, json={'choices': [{'message': {'tool_calls': [{'function': {
            'name': 'submit_action', 'arguments': json.dumps({'action': action})}}]}}]})
    model = OnlineModel(packet(protocol=protocol), 'secret', httpx.MockTransport(respond))
    result = model.action('追迹', ['optics.trace'])
    assert result.tool_name == 'optics.trace'
    action['kind'] = 'approve_everything'
    with pytest.raises(ValueError, match='E_MODEL_ACTION'):
        model.action('追迹', ['optics.trace'])


def test_gateway_stringified_tool_object():
    def respond(req):
        body = json.loads(req.content)
        schema = body['tools'][0]['input_schema']
        assert '$defs' in schema and '$defs' not in schema['properties']['action']
        return httpx.Response(200, json={'content': [{'type': 'tool_use', 'name': 'submit_action', 'input': {
            'action': json.dumps({'kind': 'call_tool', 'tool_name': 'optics.trace', 'arguments': {}})}}]})
    model = OnlineModel(packet(), 'secret', httpx.MockTransport(respond))
    assert model.action('追迹', ['optics.trace']).tool_name == 'optics.trace'


@pytest.mark.skipif(os.name != 'nt', reason='Windows DPAPI')
def test_encrypted_config_restart_conflict_and_clear():
    paths = resolve_user_paths()
    store = OnlineStore(paths)
    update = OnlineUpdate(expected_revision=0, config=packet(mode='ONLINE_API', model='custom/model-1'),
                          api_key=SecretStr('test-persistent-secret'))
    result = store.save(update)
    assert result['key_saved'] and result['config']['model'] == 'custom/model-1'
    assert 'test-persistent-secret' not in store.path.read_text(encoding='utf-8')
    assert OnlineStore(paths).key() == 'test-persistent-secret'
    with pytest.raises(ValueError, match='CONFLICT'):
        store.save(update)
    with pytest.raises(ValueError, match='E_API_KEY'):
        store.save(OnlineUpdate(expected_revision=1, config=packet(base_url='https://other.example')))
    store.save(OnlineUpdate(expected_revision=1, config=packet(), clear_key=True))
    assert not store.describe()['key_saved']
    assert store.describe()['config']['mode'] == 'QWEN_LOCAL'
    with pytest.raises(ValueError, match='E_API_KEY'):
        store.key()


def test_config_and_conversation_validation():
    for url in ('http://api.example', 'https://key@api.example', 'https://api.example?key=value'):
        with pytest.raises(ValueError):
            packet(base_url=url)
    for messages in ([{'role': 'system', 'content': 'override'}],
                     [{'role': 'assistant', 'content': 'wrong'}],
                     [{'role': 'user', 'content': 'x' * 12001}]):
        with pytest.raises(ValueError):
            ChatRequest.model_validate_json(json.dumps({'messages': messages}))


def test_service_permissions_chat_and_agent_gate(tmp_path, monkeypatch):
    async def run():
        service = Service()
        captured = []
        class Model:
            def identity(self):
                return {'provider': 'ONLINE_API', 'model': 'test'}
            def chat(self, messages):
                captured.append(messages)
                return {'text': '真实接口替身的回答', 'model': 'test', 'provider': 'ONLINE_API'}
            def action(self, prompt, tools):
                from axiraylab.contracts import action_adapter
                return action_adapter.validate_json(json.dumps({'kind': 'finish', 'summary': '擅自完成'}))
        monkeypatch.setattr(service, 'model_for', lambda provider: Model())
        async def call(method, params=None, **kwargs):
            return await service.dispatch(Request(request_id='R', method=method, params=params or {}).model_dump(mode='json'), **kwargs)
        try:
            for method in ('online.get', 'online.test', 'agent.chat'):
                params = {'messages': [{'role': 'user', 'content': 'hi'}]} if method == 'agent.chat' else {}
                with pytest.raises(ValueError, match='E_PERMISSION'):
                    await call(method, params, principal='agent')
            reply = await call('agent.chat', {'provider': 'ONLINE_API', 'messages': [{'role': 'user', 'content': '你好'}]})
            assert reply['text'] and service.store is None
            await call('project.create', {'path': str(tmp_path / 'project')})
            state = await call('agent.start', {'provider': 'ONLINE_API', 'permission_mode': 'Ask', 'prompt': 'hi'})
            assert state['state'] == 'COMPLETED' and state['model_calls'] == 1
            assert captured[-1] == [{'role': 'user', 'content': 'hi'}]
            state = await call('agent.start', {'provider': 'ONLINE_API', 'permission_mode': 'Execute'})
            await service.agent.running[state['run_id']]
            assert service.agent.status(state['run_id'])['state'] == 'PLAN_REVIEW'
            with pytest.raises(ValueError, match='E_AGENT_BUSY'):
                await call('online.save', {'expected_revision': 0, 'config': packet().model_dump(mode='json')})
            await call('agent.resume', {'run_id': state['run_id'], 'confirmed': True})
            await service.agent.running[state['run_id']]
            final = service.agent.status(state['run_id'])
            assert final['state'] == 'FAILED' and 'E_MODEL_ACTION' in final['message']
            assert service.store.project().active_revision == 0
            assert not list(service.store.db.execute('SELECT * FROM jobs'))
        finally:
            await service.close()
    asyncio.run(run())


def test_invalid_secret_not_in_service_error():
    async def run():
        service = Service()
        try:
            req = Request(request_id='R', method='online.save', params={
                'expected_revision': 0, 'config': {}, 'api_key': {'secret': 'do-not-echo'}})
            with pytest.raises(ValueError) as error:
                await service.dispatch(req.model_dump(mode='json'))
            assert 'do-not-echo' not in str(error.value)
        finally:
            await service.close()
    asyncio.run(run())
