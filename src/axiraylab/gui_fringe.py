"""模块管理与干涉工作台；界面只展示Service返回的计算证据。"""
import json

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class BackendPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.saved = window, None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('按任务能力管理传统算法、本地模型与在线 API。模型地址和名称在“模型与 API”中配置。'))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['启用', '模块', '能力', '状态'])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.online, self.local = QRadioButton('在线 API 分析'), QRadioButton('本地模型分析')
        row.addWidget(self.online)
        row.addWidget(self.local)
        layout.addLayout(row)
        row = QHBoxLayout()
        for name, callback in [('刷新模块状态', self.reload), ('保存模块配置', self.save)]:
            button = QPushButton(name)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        QTimer.singleShot(0, self.reload)

    def reload(self):
        self.window.work(lambda w: self.window.client.call('backend.list'), self.display)

    def display(self, value):
        self.saved = value
        self.table.setRowCount(len(value['modules']))
        for row, module in enumerate(value['modules']):
            enabled = QCheckBox()
            enabled.setChecked(module['id'] not in value['config']['disabled'])
            self.table.setCellWidget(row, 0, enabled)
            for col, text in enumerate((module['label'], ', '.join(module['capabilities']), module['state']), 1):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.online.setChecked(value['config']['analysis_backend'] == 'online-api')
        self.local.setChecked(value['config']['analysis_backend'] == 'qwen-local')
        self.table.resizeColumnsToContents()

    def save(self):
        if not self.saved:
            return
        config = self.saved['config']
        update = {'expected_revision': config['revision'], 'fringe_backend': config['fringe_backend'],
                  'analysis_backend': 'online-api' if self.online.isChecked() else 'qwen-local',
                  'disabled': [m['id'] for row, m in enumerate(self.saved['modules'])
                               if not self.table.cellWidget(row, 0).isChecked()]}
        self.window.work(lambda w: self.window.client.call('backend.save', update), self.display)


class FringePanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.image_ref, self.result_ref = window, None, None
        self.project_key, self.job_id = None, None
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        for label, callback in [('导入条纹图片', self.import_image), ('载入合成示例', self.example),
                                ('计算波前误差', self.solve), ('恢复历史结果', self.reload)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.status = QLabel('打开或新建项目，导入具有空间载频的灰度PNG/TIFF。')
        library = QPushButton('选择传统算法…')
        library.clicked.connect(lambda: self.window.tabs.setCurrentIndex(self.window.algorithm_tab_index))
        layout.addWidget(library)
        layout.addWidget(self.status)
        split = QSplitter(Qt.Orientation.Horizontal)
        inputs = QWidget()
        form = QFormLayout(inputs)
        self.values = {}
        for key, label, value, lower, upper, decimals in [
            ('wavelength_m', '波长 (nm)', 632.8, 1, 1000000, 3),
            ('carrier_x', '载频 X (cycle/pixel)', .125, -.45, .45, 6),
            ('carrier_y', '载频 Y (cycle/pixel)', .0625, -.45, .45, 6),
            ('bandwidth', '侧带半径 (cycle/pixel)', .035, .005, .15, 4),
            ('aperture_fraction', '有效口径/短边', .65, .2, .8, 3),
        ]:
            box = QDoubleSpinBox()
            box.setDecimals(decimals)
            box.setRange(lower, upper)
            box.setValue(value)
            self.values[key] = box
            form.addRow(label, box)
        self.reverse = QCheckBox('反转相位符号')
        self.tilt = QCheckBox('去除拟合倾斜')
        self.tilt.setChecked(True)
        form.addRow(self.reverse)
        form.addRow(self.tilt)
        self.roi = QLineEdit()
        self.roi.setPlaceholderText('可选：x,y,width,height')
        form.addRow('ROI (像素)', self.roi)
        self.reference = QLineEdit('所填载频定义的平面参考波')
        form.addRow('参考定义', self.reference)
        self.history = QListWidget()
        self.history.itemDoubleClicked.connect(self.open_history)
        form.addRow('已保存结果（双击）', self.history)
        explain = QPushButton('用分析模型解释指标摘要')
        explain.setToolTip('仅发送当前指标摘要；在线模式会发送至已配置服务，不发送原图。')
        explain.clicked.connect(self.explain)
        form.addRow(explain)
        split.addWidget(inputs)
        self.pages = QTabWidget()
        self.images = {}
        self.colorbars = {}
        for name, title in [('intensity', '原始条纹'), ('spectrum', '频谱'), ('sideband', '选定侧带'),
                            ('wrapped_rad', '包裹相位 · rad'), ('phase_rad', '解包相位 · rad'),
                            ('corrected_m', '波前 · nm'), ('residual_m', '拟合残差 · nm')]:
            view = pg.PlotWidget()
            view.setAspectLocked(True)
            view.setMinimumSize(120, 120)
            view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            image = pg.ImageItem(axisOrder='row-major')
            image.setLookupTable(pg.colormap.get('viridis').getLookupTable())
            view.addItem(image)
            if name.endswith('_m'):
                bar = pg.ColorBarItem(values=(0, 1), colorMap=pg.colormap.get('viridis'), interactive=False, label='nm')
                bar.setImageItem(image, insert_in=view.getPlotItem())
                self.colorbars[name] = bar
            self.images[name] = image
            self.pages.addTab(view, title)
        split.addWidget(self.pages)
        split.setSizes([320, 850])
        layout.addWidget(split, 2)
        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(220)
        layout.addWidget(self.summary)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.progress)
        self.timer.start(250)

    def reset(self, context):
        key = (context['path'], context['project']['id']) if context else None
        if key != self.project_key:
            self.project_key = key
            self.image_ref = self.result_ref = self.job_id = None
            self.history.clear()
            self.summary.clear()
            self.status.setText('请导入条纹图片或载入合成示例。')
            if hasattr(self.window, 'algorithm_panel'):
                self.window.algorithm_panel.reset(context)
            for image in self.images.values():
                image.clear()
            if key:
                self.reload()

    def ready(self):
        if not self.window.context:
            self.status.setText('请先从顶部新建或打开项目。')
            return False
        return True

    def import_image(self):
        if self.ready():
            path, _ = QFileDialog.getOpenFileName(self, '导入干涉强度图', '', '灰度图片 (*.png *.tif *.tiff)')
            if path:
                self.window.work(lambda w: self.window.client.call('fringe.import', {'path': path}), self.imported)

    def example(self):
        if self.ready():
            self.window.work(lambda w: self.window.client.call('fringe.example'), self.imported)

    def imported(self, value):
        self.image_ref = value['image_ref']
        self.result_ref = None
        self.summary.clear()
        for image in self.images.values():
            image.clear()
        self.status.setText(value['name']+' · '+str(value['shape'])+' · '+value['origin'])
        self.images['intensity'].setImage(np.array(value['preview']))
        self.pages.setCurrentIndex(0)

    def solve(self):
        if not self.window.algorithm_panel.loaded:
            self.status.setText('请打开项目并等待算法配置读取完成。')
            return
        if not self.ready() or not self.image_ref:
            self.status.setText('请先导入条纹图片或载入合成示例。')
            return
        try:
            settings = {k: box.value() for k, box in self.values.items()}
            settings['wavelength_m'] *= 1e-9
            settings['pipeline'] = dict(self.window.algorithm_panel.pipeline)
            settings.update(phase_sign=-1 if self.reverse.isChecked() else 1, remove_tilt=self.tilt.isChecked(),
                            reference=self.reference.text(),
                            roi=[int(v.strip()) for v in self.roi.text().split(',')] if self.roi.text().strip() else None)
            params = {'image_ref': self.image_ref, 'settings': settings}
            revision = self.window.revision()
            def run(worker):
                accepted = self.window.client.call('fringe.solve', params, revision)
                worker.job_started.emit(accepted['job_id'])
                result = self.window.client.wait_job(accepted['job_id'])
                if result['state'] != 'SUCCEEDED':
                    raise ValueError(result.get('error') or result['state'])
                ref = result['result']
                return ref, self.window.client.call('fringe.view', {'result_ref': ref})
            self.status.setText('正在提交计算…')
            worker = self.window.work(run, self.completed)
            worker.job_started.connect(self.started)
            worker.error.connect(self.failed)
        except ValueError as exc:
            self.failed(str(exc))

    def started(self, identity):
        self.job_id = identity
        self.status.setText('计算进程已启动')

    def failed(self, text):
        self.job_id = None
        self.status.setText(text)

    def progress(self):
        if self.job_id:
            event = self.window.client.events.get(self.job_id, {})
            data = event.get('payload', {})
            self.status.setText(data.get('stage') or data.get('state', '等待计算进程'))

    def completed(self, result):
        self.job_id = None
        self.result_ref, value = result
        calculation = value['calculation']
        self.image_ref = calculation['image_ref']
        settings = calculation['settings']
        # 历史结果恢复其实际算法配置，旧结果保持原默认算法。
        from axiraylab.algorithm_contracts import AlgorithmPipeline
        self.window.algorithm_panel.restore(settings.get('pipeline', AlgorithmPipeline().model_dump(mode='json')))
        for name, box in self.values.items():
            box.setValue(settings[name]*(1e9 if name == 'wavelength_m' else 1))
        self.reference.setText(settings['reference'])
        self.reverse.setChecked(settings['phase_sign'] == -1)
        self.tilt.setChecked(settings['remove_tilt'])
        self.roi.setText(','.join(map(str, settings['roi'])) if settings['roi'] else '')
        for name, image in self.images.items():
            array = np.array(value['previews'][name])
            if name.endswith('_m'):
                array *= 1e9
            if name.endswith(('_rad', '_m')):
                array = np.where(np.array(value['previews']['mask']) > .5, array, np.nan)
            image.setImage(array)
            shape = calculation['resources'][name]['shape']
            image.setRect(QRectF(-.5, -.5, 1, 1) if name in ('spectrum', 'sideband') else QRectF(0, 0, shape[1], shape[0]))
            if name in self.colorbars:
                self.colorbars[name].setLevels((float(np.nanmin(array)), float(np.nanmax(array))))
        metrics = calculation['metrics']
        lines = [f"PV = {metrics['pv_m']*1e9:.3f} nm    RMS = {metrics['rms_m']*1e9:.3f} nm",
                 '来源：'+calculation['origin']+'；模块：'+calculation['backend_id']+' '+calculation['backend_version'],
                 '参考：'+calculation['reference'],
                 '去活塞；'+('去倾斜' if calculation['settings']['remove_tilt'] else '保留倾斜'),
                 '低阶系数：'+ '，'.join(f"{z['name']} {z['value_m']*1e9:.3f} nm" for z in calculation['zernike']),
                 *calculation['suggestions']]
        chain = calculation.get('algorithms', [])
        lines.insert(2, '算法链：'+(' → '.join(step['id']+' v'+step['version'] for step in chain)
                                  if chain else '原版默认链：原始强度 → 傅里叶载频 → X/Y解包 → 六项拟合'))
        self.summary.setPlainText('\n'.join(lines))
        self.status.setText('计算完成，原图、参数和结果已保存到项目。')
        self.pages.setCurrentIndex(5)
        self.reload()

    def reload(self):
        if self.ready():
            key = self.project_key
            def display(value):
                if key != self.project_key:
                    return
                self.history.clear()
                for row in value['results']:
                    self.history.addItem(row['job_id'])
                    self.history.item(self.history.count()-1).setData(Qt.ItemDataRole.UserRole, row['ref'])
            self.window.work(lambda w: self.window.client.call('fringe.history'), display)

    def open_history(self, item):
        ref = item.data(Qt.ItemDataRole.UserRole)
        self.window.work(lambda w: (ref, self.window.client.call('fringe.view', {'result_ref': ref})), self.completed)

    def explain(self):
        if self.result_ref:
            ref = self.result_ref
            self.window.work(lambda w: self.window.client.call('fringe.explain', {'result_ref': ref}, timeout=180),
                             lambda value: self.summary.append('\n模型分析：\n'+json.dumps(value['reply'], ensure_ascii=False)))


def run_smoke(window, project, evidence, reopen=False, algorithms=False):
    """冻结程序验收使用与用户相同的按钮和历史入口。"""
    from PySide6.QtWidgets import QApplication
    evidence.mkdir(parents=True, exist_ok=True)
    panel = window.fringe_panel
    state = {'step': 0, 'ticks': 0}
    timer = QTimer(window)
    def finish(error=None):
        timer.stop()
        result = {'ok': error is None, 'error': error, 'reopen': reopen,
                  'result_ref': panel.result_ref, 'summary': panel.summary.toPlainText(),
                  'pipeline': window.algorithm_panel.pipeline}
        (evidence/'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        if not error:
            window.grab().save(str(evidence/'wavefront.png'))
            panel.pages.setCurrentIndex(0)
            window.grab().save(str(evidence/'fringes.png'))
            window.tabs.setCurrentIndex(window.backend_tab_index)
            window.grab().save(str(evidence/'modules.png'))
            window.tabs.setCurrentIndex(window.algorithm_tab_index)
            window.grab().save(str(evidence/'algorithms.png'))
        window.close()
        QApplication.instance().exit(1 if error else 0)
    def tick():
        state['ticks'] += 1
        if state['ticks'] > 240:
            finish('TIMEOUT: '+panel.status.text()+' '+window.logs.toPlainText())
            return
        try:
            if state['step'] == 0:
                context = window.client.call('project.open' if reopen else 'project.create', {'path': str(project.resolve())})
                window.update_context(context)
                window.tabs.setCurrentIndex(window.fringe_tab_index)
                if not reopen and not algorithms:
                    next(b for b in panel.findChildren(QPushButton) if b.text() == '载入合成示例').click()
                state['step'] = 1
            elif state['step'] == 1 and algorithms and not reopen and window.algorithm_panel.loaded:
                library = window.algorithm_panel
                if not library.buttons:
                    return
                library.buttons['gaussian'].click()
                library.buttons['unwrap-yx'].click()
                library.sigma.setValue(.6)
                library.save()
                state['step'] = 10
            elif state['step'] == 10 and window.algorithm_panel.revision == 1:
                panel.example()
                state['step'] = 11
            elif state['step'] == 11 and panel.image_ref:
                panel.solve()
                state['step'] = 2
            elif state['step'] == 1:
                if reopen and panel.history.count():
                    panel.open_history(panel.history.item(0))
                    state['step'] = 2
                elif not reopen and panel.image_ref:
                    next(b for b in panel.findChildren(QPushButton) if b.text() == '计算波前误差').click()
                    state['step'] = 2
            elif state['step'] == 2 and panel.result_ref:
                window.client.call('project.save')
                state['step'] = 3
            elif state['step'] == 3:
                if algorithms and (window.algorithm_panel.pipeline['preprocess'] != 'gaussian'
                                   or 'unwrap-yx v1.0' not in panel.summary.toPlainText()):
                    raise ValueError('E_ALGORITHM_SMOKE: 算法配置未恢复')
                finish()
            if panel.status.text().startswith('E_'):
                finish(panel.status.text())
        except Exception as exc:
            finish(str(exc))
    timer.timeout.connect(tick)
    timer.start(500)
