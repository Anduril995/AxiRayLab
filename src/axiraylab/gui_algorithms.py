"""传统算法库展示与选择；配置保存统一经Service。"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from axiraylab.algorithm_contracts import AlgorithmPipeline


class AlgorithmPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.pipeline = AlgorithmPipeline().model_dump(mode='json')
        self.revision = 0
        self.key = None
        self.loaded = False
        self.rows = []
        self.buttons = {}
        self.groups = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('传统算法库 · 每个阶段选择一个算法，按预处理 → 载频解调 → 相位恢复 → 波前分析执行。'))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['使用', '阶段', '算法', '版本', '状态'])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(self.describe)
        layout.addWidget(self.table, 2)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(150)
        layout.addWidget(self.details)
        row = QHBoxLayout()
        row.addWidget(QLabel('高斯平滑 sigma（像素）'))
        self.sigma = QDoubleSpinBox()
        self.sigma.setRange(.1, 1.)
        self.sigma.setDecimals(2)
        self.sigma.setValue(.5)
        row.addWidget(self.sigma)
        row.addStretch()
        layout.addLayout(row)
        row = QHBoxLayout()
        for label, callback in [('保存并应用到当前项目', self.save), ('重新读取项目配置', self.reload),
                                ('进入干涉分析', self.open_fringe)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.status = QLabel('打开项目后可保存算法选择。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        QTimer.singleShot(0, self.load_catalogue)

    def load_catalogue(self):
        self.window.work(lambda w: self.window.client.call('algorithm.list'), self.display_catalogue)

    def display_catalogue(self, value):
        self.rows = value['algorithms']
        self.table.setRowCount(len(self.rows))
        stages = {'preprocess': '1 · 预处理', 'spectrum': '2 · 载频解调',
                  'phase': '3 · 相位恢复', 'analysis': '4 · 波前分析'}
        for row, spec in enumerate(self.rows):
            button = QRadioButton()
            button.setEnabled(spec.get('status', 'available') == 'available')
            group = self.groups.setdefault(spec['stage'], QButtonGroup(self))
            group.addButton(button)
            self.buttons[spec['id']] = button
            self.table.setCellWidget(row, 0, button)
            state = '可用' if button.isEnabled() else '已收录 · 待适配'
            for col, text in enumerate((stages[spec['stage']], spec['label'], spec['version'], state), 1):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.restore(self.pipeline)
        self.table.setCurrentCell(0, 2)

    def describe(self, row, *_):
        if 0 <= row < len(self.rows):
            spec = self.rows[row]
            self.details.setPlainText(f"{spec['label']} · {spec['id']} v{spec['version']}\n"
                                      f"{spec['description']}\n输入：{spec['input']} → 输出：{spec['output']}\n"
                                      f"参数：{', '.join(spec['parameters']) or '无'}\n实现：{spec['implementation']}\n"
                                      f"来源：{spec.get('source_url') or 'AxiRayLab'} · 许可：{spec.get('license') or '项目代码'}")

    def restore(self, pipeline):
        self.pipeline = AlgorithmPipeline.model_validate(pipeline).model_dump(mode='json')
        for key in (self.pipeline['preprocess'], 'fft-carrier', self.pipeline['phase'], 'zernike-six'):
            if key in self.buttons:
                self.buttons[key].setChecked(True)
        self.sigma.setValue(self.pipeline['gaussian_sigma_px'])

    def reset(self, context):
        key = (context['path'], context['project']['id']) if context else None
        if key != self.key:
            self.key = key
            self.restore(AlgorithmPipeline().model_dump(mode='json'))
            self.revision = 0
            self.loaded = False
            if key:
                self.reload()

    def reload(self):
        if not self.window.context:
            return
        key = self.key
        def loaded(value):
            if key == self.key:
                self.revision = value['revision']
                self.restore(value['pipeline'])
                self.loaded = True
                self.status.setText(f'已读取当前项目算法配置 · v{self.revision}')
        self.window.work(lambda w: self.window.client.call('algorithm.get'), loaded)

    def save(self):
        if not self.window.context or not self.buttons or not self.loaded:
            self.status.setText('请先打开项目并等待算法库加载。')
            return
        pipeline = AlgorithmPipeline(
            preprocess='gaussian' if self.buttons['gaussian'].isChecked() else 'identity',
            phase='unwrap-yx' if self.buttons['unwrap-yx'].isChecked() else 'unwrap-xy',
            gaussian_sigma_px=self.sigma.value()).model_dump(mode='json')
        key = self.key
        params = {'expected_revision': self.revision, 'pipeline': pipeline}
        def saved(value):
            if key == self.key:
                self.revision = value['revision']
                self.restore(value['pipeline'])
                self.status.setText(f'算法配置已保存并应用 · v{self.revision}；下一次计算使用此配置。')
        self.window.work(lambda w: self.window.client.call('algorithm.save', params), saved)

    def open_fringe(self):
        self.window.tabs.setCurrentIndex(self.window.fringe_tab_index)
