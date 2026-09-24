import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit

from axiraylab.gui import Window


def test_api_form_persistence_free_model_and_conversation(qtbot, monkeypatch):
    window = Window()
    qtbot.addWidget(window)
    try:
        window.show()
        qtbot.waitUntil(lambda: window.model_settings.saved is not None, timeout=15000)
        panel = window.model_settings
        assert isinstance(panel.model, QLineEdit)
        qtbot.mouseClick(window.model_config_button, Qt.MouseButton.LeftButton)
        assert window.tabs.currentIndex() == window.model_tab_index
        panel.online.setChecked(True)
        panel.base_url.setText('https://api.example/custom')
        panel.model.setText('custom/arbitrary-model')
        panel.key.setText('test-gui-secret')
        qtbot.mouseClick(panel.save_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: panel.saved['revision'] == 1, timeout=15000)
        assert window.selected_provider() == 'ONLINE_API'
        assert not panel.key.text()
        assert 'test-gui-secret' not in window.logs.toPlainText()
        original = window.client.call
        calls = []
        def call(method, params=None, *args, **kwargs):
            if method == 'chat.send':
                from axiraylab.chat_history import ChatHistory, ChatSend
                from axiraylab.config import resolve_user_paths
                calls.append(params)
                history = ChatHistory(resolve_user_paths())
                request = ChatSend(**params)
                rows, _ = history.prepare(request, {'model': 'custom/arbitrary-model'})
                reply = {'text': '<b>纯文本回复</b>', 'model': 'custom/arbitrary-model', 'provider': 'ONLINE_API'}
                return {'session': history.append(rows, request, reply), 'reply': reply}
            return original(method, params, *args, **kwargs)
        monkeypatch.setattr(window.client, 'call', call)
        window.prompt.setPlainText('第一轮')
        qtbot.mouseClick(window.agent_chat.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.agent_chat.busy, timeout=15000)
        assert '<b>纯文本回复</b>' in window.agent_chat.transcript.toPlainText()
        window.prompt.setPlainText('第二轮')
        qtbot.mouseClick(window.agent_chat.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.agent_chat.busy, timeout=15000)
        assert calls[-1]['expected_turn'] == 1 and calls[-1]['session_id']
        assert window.context is None
        window.provider.setCurrentIndex(1)
        assert not window.agent_chat.messages
        with pytest.raises(RuntimeError, match='E_MODEL_MISSING'):
            original('agent.chat', {'messages': [{'role': 'user', 'content': 'hi'}]})
    finally:
        window.close()
    reopened = Window()
    qtbot.addWidget(reopened)
    try:
        qtbot.waitUntil(lambda: reopened.model_settings.saved is not None, timeout=15000)
        assert reopened.selected_provider() == 'ONLINE_API'
        assert reopened.model_settings.model.text() == 'custom/arbitrary-model'
        assert not reopened.model_settings.key.text()
        assert reopened.client.call('online.get')['key_saved']
        qtbot.waitUntil(lambda: reopened.agent_chat.turns == 2 and not reopened.agent_chat.busy, timeout=15000)
        assert len(reopened.agent_chat.messages) == 4
        assert '第一轮' in reopened.agent_chat.transcript.toPlainText()
    finally:
        reopened.close()
