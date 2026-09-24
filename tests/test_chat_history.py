import asyncio
import json

import pytest

from axiraylab.chat_history import ChatHistory, ChatSend
from axiraylab.config import resolve_user_paths
from axiraylab.contracts import Request
from axiraylab.service import Service


def turn(history, text='你好', session_id=None, count=0, identity=None):
    request = ChatSend(provider='ONLINE_API', text=text, session_id=session_id, expected_turn=count)
    rows, messages = history.prepare(request, identity or {'model': 'model-a'})
    result = history.append(rows, request, {'text': '回答', 'model': 'model-a'})
    return result, messages


def test_restart_sessions_and_conflict():
    paths = resolve_user_paths()
    history = ChatHistory(paths)
    first, _ = turn(history)
    second, messages = turn(ChatHistory(paths), '继续', first['id'], 1)
    assert len(messages) == 3 and second['turns'] == 2
    listed = ChatHistory(paths).list()
    assert listed['sessions'][0]['id'] == first['id'] and listed['sessions'][0]['turns'] == 2
    assert history.describe(history.read(first['id']))['messages'] == second['messages']
    with pytest.raises(ValueError, match='E_CHAT_CONFLICT'):
        turn(history, '旧窗口的消息', first['id'], 1)
    with pytest.raises(ValueError, match='E_CHAT_MODEL_CHANGED'):
        turn(history, '其他模型', first['id'], 2, {'model': 'model-b'})
    other, _ = turn(history, '新会话', identity={'model': 'model-b'})
    assert other['id'] != first['id'] and len(history.list()['sessions']) == 2
    rows = history.path(first['id']).read_text(encoding='utf-8').splitlines()
    assert json.loads(rows[0])['type'] == 'session_meta'
    assert [json.loads(row)['type'] for row in rows[1:]] == ['turn', 'turn']


def test_atomic_failure_preserves_previous_history(monkeypatch):
    history = ChatHistory(resolve_user_paths())
    session, _ = turn(history)
    path = history.path(session['id'])
    before = path.read_bytes()
    def fail(*args):
        raise OSError('disk unavailable')
    monkeypatch.setattr('axiraylab.chat_history.os.replace', fail)
    with pytest.raises(OSError):
        turn(history, '下一轮', session['id'], 1)
    assert path.read_bytes() == before
    assert not list(history.root.glob('.chat-*'))


def test_corruption_is_preserved_and_path_is_rejected():
    history = ChatHistory(resolve_user_paths())
    session, _ = turn(history)
    path = history.path(session['id'])
    path.write_bytes(b'{broken\n')
    with pytest.raises(ValueError, match='E_CHAT_HISTORY'):
        history.read(session['id'])
    assert history.list()['unreadable'] == 1 and path.read_bytes() == b'{broken\n'
    with pytest.raises(ValueError):
        history.read('../settings')


def test_context_trimming_preserves_archived_messages():
    history = ChatHistory(resolve_user_paths())
    session = None
    for i in range(18):
        session, sent = turn(history, str(i), session['id'] if session else None, i)
    assert len(session['messages']) == 36
    assert len(sent) == 31 and sent[0]['content'] == '2'
    assert history.describe(history.read(session['id']))['messages'][0]['content'] == '0'


def test_service_saves_reopens_and_limits_model_access(monkeypatch):
    captures = []
    class Model:
        key = 'sensitive-test-token'
        def identity(self):
            return {'model': 'api-model', 'revision': 1, 'provider': 'ONLINE_API'}
        def chat(self, messages):
            captures.append(messages)
            return {'text': 'ok', 'model': 'api-model', 'provider': 'ONLINE_API'}
    async def run():
        service = Service()
        monkeypatch.setattr(service, 'model_for', lambda p: Model())
        async def call(method, params=None, **kwargs):
            return await service.dispatch(Request(request_id='R', method=method, params=params or {}).model_dump(mode='json'), **kwargs)
        try:
            for method, params in [('chat.list', {}), ('chat.open', {'session_id': 'CHAT-' + 'a' * 32}),
                                   ('chat.send', {'provider': 'ONLINE_API', 'text': 'test'})]:
                with pytest.raises(ValueError, match='E_PERMISSION'):
                    await call(method, params, principal='agent')
            saved = (await call('chat.send', {'provider': 'ONLINE_API', 'text': '你好 sensitive-test-token'}))['session']
            assert 'sensitive-test-token' not in json.dumps(saved)
            loaded = await call('chat.open', {'session_id': saved['id']})
            assert loaded['turns'] == 1
            result = await call('chat.send', {'provider': 'ONLINE_API', 'text': '继续',
                                            'session_id': saved['id'], 'expected_turn': 1})
            assert result['session']['turns'] == 2 and len(captures[-1]) == 3
            assert 'sensitive-test-token' not in json.dumps(captures[-1])
            assert service.store is None
        finally:
            await service.close()
    asyncio.run(run())
