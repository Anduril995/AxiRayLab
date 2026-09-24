"""资料权利和项目证据界面；操作统一交给宿主应用服务。"""
import json
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from axiraylab.gui_presentation import details_json


class IntegrationPanel(QTabWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.previewed = None
        self.assets = []
        self.next_before_seq = None
        self.project_id = None
        self.last_search = None
        self.last_report = None
        document = QWidget()
        layout = QVBoxLayout(document)
        layout.addWidget(QLabel('项目资料 · 预览导入 · 权利复核'))
        form = QFormLayout()
        self.title = QLineEdit()
        self.owner = QLineEdit()
        self.revision = QLineEdit()
        form.addRow('标题', self.title)
        form.addRow('原始权利人', self.owner)
        form.addRow('资料版本 / 日期', self.revision)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.button(row, '预览TXT / MD', self.preview)
        self.import_button = self.button(row, '确认导入隔离区', self.import_document)
        self.button(row, '刷新资料', self.refresh)
        layout.addLayout(row)
        self.preview_text = QPlainTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMaximumHeight(110)
        layout.addWidget(self.preview_text)
        self.asset_choice = QComboBox()
        layout.addWidget(self.asset_choice)
        form = QFormLayout()
        self.license = QLineEdit()
        self.license.setPlaceholderText('许可标识或经确认的自有权利；UNKNOWN不能批准')
        self.notes = QLineEdit()
        self.notes.setPlaceholderText('记录本地检索授权依据及例外；单人复核记录当前操作系统用户')
        self.license_text = QPlainTextEdit()
        self.license_text.setPlaceholderText('粘贴实际许可或授权文本，不从文档内容自动认定权利')
        self.license_text.setMaximumHeight(100)
        form.addRow('权利依据', self.license)
        form.addRow('复核说明', self.notes)
        form.addRow('许可 / 授权文本', self.license_text)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.review_button = self.button(row, '批准仅本地检索', lambda: self.review('APPROVED'))
        self.button(row, '撤销检索权限', lambda: self.review('REVOKED'))
        layout.addLayout(row)
        self.document_status = QLabel('暂无已配置资料；需要你确认权利后才能检索。')
        self.document_status.setWordWrap(True)
        layout.addWidget(self.document_status)
        self.addTab(document, '资料与权利')

        search = QWidget()
        layout = QVBoxLayout(search)
        layout.addWidget(QLabel('项目资料检索 · 支持中文术语和API标识'))
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setMaxLength(256)
        self.query.setPlaceholderText('中文术语或API标识，例如：支撑去除 / system.trace')
        row.addWidget(self.query)
        self.search_button = self.button(row, '检索批准资料', self.search)
        layout.addLayout(row)
        self.search_text = QPlainTextEdit()
        self.search_text.setReadOnly(True)
        layout.addWidget(self.search_text)
        self.addTab(search, '引用检索')

        evidence = QWidget()
        layout = QVBoxLayout(evidence)
        layout.addWidget(QLabel('项目证据 · 操作历史 · 备份恢复'))
        row = QHBoxLayout()
        self.button(row, '能力与待配置项', self.show_capabilities)
        self.report_button = self.button(row, '项目证据报告', self.show_report)
        self.button(row, '另存报告JSON', self.export_report)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.button(row, '最新事件', lambda: self.show_history(True))
        self.button(row, '更早事件', lambda: self.show_history(False))
        self.button(row, '新目录备份并验证', self.backup)
        layout.addLayout(row)
        self.evidence_text = QPlainTextEdit()
        self.evidence_text.setReadOnly(True)
        layout.addWidget(self.evidence_text)
        self.addTab(evidence, '证据与备份')

    def button(self, layout, text, callback):
        button = QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def reset_project(self, project_id):
        if project_id == self.project_id:
            return
        self.project_id = project_id
        self.assets = []
        self.previewed = None
        self.last_search = self.last_report = None
        self.next_before_seq = None
        self.asset_choice.clear()
        for widget in (self.preview_text, self.search_text, self.evidence_text):
            widget.clear()
        self.document_status.setText('请刷新当前项目资料；导入的资料默认隔离。')

    def preview(self):
        path, _ = QFileDialog.getOpenFileName(self, '预览本地资料', '', 'Text (*.txt *.md)')
        if path:
            def received(result):
                self.previewed = (path, result['sha256'])
                self.title.setText(Path(path).stem)
                self.preview_text.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))
            self.host.work(lambda w: self.host.client.call('knowledge.preview', {'path': path}), received)

    def import_document(self):
        if self.previewed is None:
            return self.host.error('请先预览资料')
        path, digest = self.previewed
        params = {'path': path, 'expected_sha256': digest, 'title': self.title.text(),
                  'upstream_owner': self.owner.text(), 'source_uri': Path(path).resolve().as_uri(),
                  'upstream_revision': self.revision.text()}
        revision = self.host.revision()
        self.host.work(lambda w: self.host.client.call('knowledge.import', params, revision), self.changed)

    def changed(self, result):
        self.document_status.setText(f"{result['title']} · {result['review_status']} · 复核人：{result.get('reviewer') or '未复核'}")
        self.refresh()

    def refresh(self):
        def received(result):
            self.assets = result['assets']
            self.asset_choice.clear()
            for asset in self.assets:
                self.asset_choice.addItem(f"{asset['title']} | {asset['review_status']} | v{asset['revision']}")
        self.host.work(lambda w: self.host.client.call('knowledge.list'), received)

    def review(self, decision):
        index = self.asset_choice.currentIndex()
        if not 0 <= index < len(self.assets):
            return self.host.error('请先选择资料')
        asset = self.assets[index]
        params = {'asset_id': asset['asset_id'], 'expected_asset_revision': asset['revision'], 'decision': decision,
                  'license_expression': self.license.text(), 'license_text': self.license_text.toPlainText(),
                  'review_notes': self.notes.text(), 'allowed_uses': ['LOCAL_RETRIEVAL'] if decision == 'APPROVED' else []}
        revision = self.host.revision()
        self.host.work(lambda w: self.host.client.call('knowledge.review', params, revision), self.changed)

    def search(self):
        params = {'query': self.query.text()}
        self.host.work(lambda w: self.host.client.call('knowledge.search', params), self.show_search)

    def show_search(self, result):
        self.last_search = result
        text = [result['mode']+' | '+result['notice']]
        for hit in result['hits']:
            text.append(f"\n{hit['title']} / {hit['section']} / {hit['page_or_line']}\n"
                        f"来源：{hit['source_uri']} | {hit['license']}\n"
                        f"片段：{hit['chunk_id']} | SHA256：{hit['content_hash']}\n{hit['text']}")
        if not result['hits']:
            text.append('没有匹配的已批准资料。')
        self.search_text.setPlainText('\n'.join(text))

    def display(self, value):
        self.evidence_text.setPlainText(details_json(value))

    def show_capabilities(self):
        self.host.work(lambda w: self.host.client.call('application.capabilities'), self.display)

    def show_report(self):
        def received(result):
            self.last_report = result
            self.display(result)
        self.host.work(lambda w: self.host.client.call('project.report'), received)

    def export_report(self):
        path, _ = QFileDialog.getSaveFileName(self, '新文件导出项目证据清单', '', 'JSON (*.json)')
        if path:
            def received(result):
                try:
                    with Path(path).open('x', encoding='utf-8') as stream:
                        json.dump(result, stream, ensure_ascii=False, indent=2)
                    self.last_report = result
                    self.display({'exported': path})
                except OSError as exc:
                    self.host.error(str(exc))
            self.host.work(lambda w: self.host.client.call('project.report'), received)

    def show_history(self, reset):
        if not reset and self.next_before_seq is None:
            return self.host.error('当前没有更早的事件；先读取最新事件')
        params = {'before_seq': None if reset else self.next_before_seq}
        def received(result):
            self.next_before_seq = result['next_before_seq']
            self.display(result)
        self.host.work(lambda w: self.host.client.call('project.history', params), received)

    def backup(self):
        path, _ = QFileDialog.getSaveFileName(self, '选择新的备份目录', self.host.default_project_directory(), 'Project (*.olm)')
        if path:
            self.host.work(lambda w: self.host.client.call('project.backup', {'path': path}), self.display)
