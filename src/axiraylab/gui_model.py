"""模型配置与对话显示；网络、凭据及模型调用均经由 Service。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class ModelSettings(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.saved = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.local, self.online = QRadioButton('本地 Qwen'), QRadioButton('在线 API')
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.local)
        self.mode_group.addButton(self.online)
        self.local.setChecked(True)
        row = QHBoxLayout()
        row.addWidget(self.local)
        row.addWidget(self.online)
        form.addRow('默认模式', row)
        self.anthropic, self.openai = QRadioButton('Anthropic 兼容'), QRadioButton('OpenAI 兼容')
        self.protocol_group = QButtonGroup(self)
        self.protocol_group.addButton(self.anthropic)
        self.protocol_group.addButton(self.openai)
        self.anthropic.setChecked(True)
        row = QHBoxLayout()
        row.addWidget(self.anthropic)
        row.addWidget(self.openai)
        form.addRow('API 协议', row)
        self.base_url = QLineEdit()
        self.base_url.setPlaceholderText('https://服务地址/路径')
        self.model = QLineEdit()
        self.model.setPlaceholderText('填写服务商提供的模型名称')
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('填写 API 密钥')
        form.addRow('API 地址', self.base_url)
        form.addRow('模型名称', self.model)
        form.addRow('API 密钥', self.key)
        self.clear_key = QCheckBox('清除已保存密钥')
        form.addRow('', self.clear_key)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(64, 8192)
        self.max_tokens.setValue(2048)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 120)
        self.timeout.setValue(60)
        self.timeout.setSuffix(' 秒')
        form.addRow('最大输出 token', self.max_tokens)
        form.addRow('请求超时', self.timeout)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.save_button = QPushButton('保存配置')
        self.save_button.clicked.connect(self.save)
        self.test_button = QPushButton('测试已保存连接')
        self.test_button.clicked.connect(self.test)
        self.reload_button = QPushButton('重新读取')
        self.reload_button.clicked.connect(self.reload)
        for button in (self.save_button, self.test_button, self.reload_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.status = QLabel('正在读取模型配置…')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

    def reload(self):
        self.window.work(lambda w: self.window.client.call('online.get'), self.show_config)

    def show_config(self, result):
        initial = self.saved is None
        self.saved = result['config']
        cfg = self.saved
        self.local.setChecked(cfg['mode'] == 'QWEN_LOCAL')
        self.online.setChecked(cfg['mode'] == 'ONLINE_API')
        self.anthropic.setChecked(cfg['protocol'] == 'ANTHROPIC')
        self.openai.setChecked(cfg['protocol'] == 'OPENAI')
        self.base_url.setText(cfg['base_url'])
        self.model.setText(cfg['model'])
        self.key.clear()
        self.key.setPlaceholderText('密钥已保存；留空则保持' if result['key_saved'] else '填写 API 密钥')
        self.clear_key.setChecked(False)
        self.max_tokens.setValue(cfg['max_tokens'])
        self.timeout.setValue(cfg['timeout_s'])
        self.status.setText('配置已读取 · 密钥已保存' if result['key_saved'] else '配置已读取 · 请填写 API 密钥')
        self.window.provider.setCurrentIndex(2 if cfg['mode'] == 'ONLINE_API' else 1)
        if initial:
            self.window.agent_chat.refresh(auto_open=True)

    def save(self):
        if self.saved is None:
            return self.window.error('请先读取模型配置')
        config = dict(self.saved, mode='ONLINE_API' if self.online.isChecked() else 'QWEN_LOCAL',
                      protocol='ANTHROPIC' if self.anthropic.isChecked() else 'OPENAI',
                      base_url=self.base_url.text().strip(), model=self.model.text().strip(),
                      max_tokens=self.max_tokens.value(), timeout_s=self.timeout.value())
        params = {'expected_revision': self.saved['revision'], 'config': config,
                  'clear_key': self.clear_key.isChecked()}
        if self.key.text():
            params['api_key'] = self.key.text()
        self.save_button.setEnabled(False)
        def saved(result):
            self.show_config(result)
            self.window.agent_chat.clear()
            self.window.agent_chat.refresh()
            self.status.setText('模型配置已保存')
        worker = self.window.work(lambda w: self.window.client.call('online.save', params), saved)
        worker.finished.connect(lambda: self.save_button.setEnabled(True))

    def test(self):
        self.test_button.setEnabled(False)
        self.status.setText('正在发送连接测试消息…')
        worker = self.window.work(lambda w: self.window.client.call('online.test', timeout=135),
                                  lambda result: self.status.setText(result['model'] + '：' + result['text']))
        worker.error.connect(lambda error: self.status.setText(error))
        worker.finished.connect(lambda: self.test_button.setEnabled(True))


class AgentChat(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.messages = []
        self.session_id = None
        self.turns = 0
        self.history_ready = False
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.history_button = QPushButton('历史会话')
        self.history_button.setCheckable(True)
        self.history_button.setChecked(True)
        layout.addWidget(self.history_button)
        self.history = QListWidget()
        self.history.setMaximumHeight(110)
        self.history.itemClicked.connect(self.open_session)
        self.history_button.toggled.connect(self.history.setVisible)
        layout.addWidget(self.history)
        self.transcript = QTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText('在上方输入问题，点击发送消息。')
        layout.addWidget(self.transcript)
        row = QHBoxLayout()
        self.send_button = QPushButton('发送消息')
        self.send_button.clicked.connect(self.send)
        self.clear_button = QPushButton('新建对话')
        self.clear_button.clicked.connect(self.clear)
        row.addWidget(self.send_button)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self.status = QLabel('就绪')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

    def clear(self):
        if not self.busy:
            self.messages = []
            self.session_id = None
            self.turns = 0
            self.transcript.clear()
            self.status.setText('就绪')
            self.history.clearSelection()

    def refresh(self, auto_open=False):
        def loaded(result):
            self.history_ready = True
            self.history.clear()
            for session in result['sessions']:
                item = QListWidgetItem(session['title'])
                item.setData(Qt.ItemDataRole.UserRole, session['id'])
                item.setToolTip(session['updated_at'] + '\n' + str(session['identity'].get('model', 'Qwen3.5-9B')))
                self.history.addItem(item)
                if session['id'] == self.session_id:
                    self.history.setCurrentItem(item)
            if result['unreadable']:
                self.status.setText('部分历史文件无法读取，原文件已保留')
            if auto_open and result['sessions'] and not self.busy and self.session_id is None:
                self.open_session(self.history.item(0))
        self.window.work(lambda w: self.window.client.call('chat.list'), loaded)

    def show_session(self, session):
        self.session_id = session['id']
        self.turns = session['turns']
        self.messages = session['messages']
        self.window.provider.blockSignals(True)
        self.window.provider.setCurrentIndex(2 if session['provider'] == 'ONLINE_API' else 1)
        self.window.provider.blockSignals(False)
        self.transcript.setPlainText('\n\n'.join(('你' if m['role'] == 'user' else '助手') + '：\n' + m['content']
                                                for m in self.messages))
        bar = self.transcript.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.status.setText('会话已恢复')

    def open_session(self, item):
        if self.busy or item is None:
            return
        session_id = item.data(Qt.ItemDataRole.UserRole)
        self.set_busy(True)
        worker = self.window.work(lambda w: self.window.client.call('chat.open', {'session_id': session_id}), self.show_session)
        worker.finished.connect(lambda: self.set_busy(False))

    def set_busy(self, value):
        self.busy = value
        for widget in (self.send_button, self.clear_button, self.history, self.window.provider):
            widget.setEnabled(not value)

    def send(self):
        if self.busy:
            return
        provider = self.window.selected_provider()
        if provider == 'REPLAY_TEST':
            return self.window.error('对话请选择本地模型或在线 API')
        prompt = self.window.prompt.toPlainText().strip()
        if not prompt:
            return self.window.error('请输入消息')
        params = {'session_id': self.session_id, 'expected_turn': self.turns, 'provider': provider, 'text': prompt}
        self.set_busy(True)
        self.status.setText('正在等待模型回复…')
        def received(result):
            self.show_session(result['session'])
            self.status.setText(result['reply']['model'] + ' · 已保存')
            self.refresh()
            if self.window.prompt.toPlainText().strip() == prompt:
                self.window.prompt.clear()
        worker = self.window.work(lambda w: self.window.client.call('chat.send', params, timeout=135), received)
        worker.error.connect(lambda error: self.status.setText(error))
        def finished():
            self.set_busy(False)
        worker.finished.connect(finished)


def run_online_smoke(window, evidence, resume=False):
    """显式命令行验收入口：经真实 GUI 按钮和 Service 完成两轮在线对话。"""
    import json
    import time

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    evidence.mkdir(parents=True, exist_ok=True)
    stage = 0
    baseline = 0
    deadline = time.monotonic() + 145
    timer = QTimer(window)
    timer.setInterval(150)

    def finish(passed, error=None):
        timer.stop()
        (evidence / 'verification.json').write_text(json.dumps({
            'passed': passed, 'error': error, 'messages': window.agent_chat.messages,
            'status': window.agent_chat.status.text(), 'provider': window.selected_provider(),
            'session_id': window.agent_chat.session_id, 'resumed': resume, 'restored_messages': baseline,
            'checks': ['saved configuration', 'GUI send', 'Service online API', 'two-turn context', 'screenshots'],
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        window.close()
        QApplication.instance().exit(0 if passed else 1)

    def advance():
        nonlocal stage, baseline
        if time.monotonic() > deadline:
            finish(False, 'GUI 在线验证超时')
            return
        try:
            if (stage == 0 and window.model_settings.saved and window.agent_chat.history_ready
                    and not window.agent_chat.busy):
                assert window.selected_provider() == 'ONLINE_API'
                assert not window.model_settings.key.text()
                window.model_config_button.click()
                assert window.tabs.currentIndex() == window.model_tab_index
                if resume:
                    baseline = len(window.agent_chat.messages)
                    assert baseline >= 4 and window.agent_chat.session_id
                    window.prompt.setPlainText('请再次回复我们之前的会话标记，只回复标记。')
                else:
                    window.agent_chat.clear()
                    window.prompt.setPlainText('请记住本轮标记 AXR-683，只回复已记住。')
                window.agent_chat.send_button.click()
                stage = 2 if resume else 1
            elif stage == 1 and not window.agent_chat.busy:
                assert len(window.agent_chat.messages) == 2, window.agent_chat.status.text()
                window.prompt.setPlainText('刚才的标记是什么？只回复标记。')
                window.agent_chat.send_button.click()
                stage = 2
            elif stage == 2 and not window.agent_chat.busy:
                assert len(window.agent_chat.messages) == (baseline + 2 if resume else 4), window.agent_chat.status.text()
                assert 'AXR-683' in window.agent_chat.messages[-1]['content']
                window.grab().save(str(evidence / 'online-chat.png'))
                finish(True)
        except Exception as exc:
            finish(False, str(exc))
    timer.timeout.connect(advance)
    timer.start()
