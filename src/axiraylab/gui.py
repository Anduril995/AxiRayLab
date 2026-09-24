"""PySide6工程工作台；所有业务操作在后台通过Service完成。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from axiraylab.branding import setup_branding
from axiraylab.client import Client
from axiraylab.gui_presentation import details_json, display_value, summary_rows
from axiraylab.gui_theme import apply_theme


class Work(QThread):
    result = Signal(object)
    error = Signal(str)
    job_started = Signal(str)

    def __init__(self, function):
        super().__init__()
        self.function = function

    def run(self):
        try:
            self.result.emit(self.function(self))
        except Exception as exc:
            self.error.emit(str(exc))


class Window(QMainWindow):
    def __init__(self):
        apply_theme()
        setup_branding()
        super().__init__()
        self.setWindowTitle('AxiRayLab — 光学设计与装调工作台')
        self.resize(1440, 900)
        self.client = Client()
        self.context = None
        self.proposal_id = None
        self.agent_id = None
        self.active_job = None
        self.workers = []
        self.last_result = None
        self.user_settings = None
        self.setup()
        QTimer.singleShot(0, self.load_settings)
        QTimer.singleShot(0, self.model_settings.reload)

    def setup(self):
        from axiraylab.gui_workbench import setup_menus
        setup_menus(self)
        self.section_title = QLabel('光学处方')
        self.section_title.setObjectName('sectionTitle')
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.section_title)
        layout.addWidget(self.tabs)
        self.setCentralWidget(central)

        prescription = QWidget()
        pl = QVBoxLayout(prescription)
        self.project_label = QLabel('从顶部“新建项目”或“打开项目”开始，计算结果将在审核后保存为新版本。')
        pl.addWidget(self.project_label)
        self.prescription = QTableWidget(0, 3)
        self.prescription.setHorizontalHeaderLabels(['Parameter', 'SI value', 'Status'])
        self.prescription.horizontalHeader().setStretchLastSection(True)
        self.prescription.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        pl.addWidget(self.prescription)
        row = QHBoxLayout()
        row.addWidget(QLabel('镜面 Y 倾角 (µrad)'))
        self.beta = QDoubleSpinBox()
        self.beta.setRange(-100,100)
        self.beta.setDecimals(6)
        self.beta.setValue(10)
        row.addWidget(self.beta)
        self.add_button(row, '生成参数提案', self.propose_edit)
        self.trace_button = self.add_button(row, '光线追迹', lambda: self.compute('optics.trace'))
        pl.addLayout(row)
        self.tabs.addTab(prescription, 'Prescription')

        analysis = QWidget()
        al = QVBoxLayout(analysis)
        self.result_table = QTableWidget(0, 4)
        self.result_table.setHorizontalHeaderLabels(['Metric', 'Before', 'Candidate', 'Unit / assessment'])
        self.result_table.horizontalHeader().setStretchLastSection(True)
        self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        al.addWidget(self.result_table)
        self.plot = pg.PlotWidget(background='#1f1f1f')
        self.plot.setLabel('bottom', 'World X', units='m')
        self.plot.setLabel('left', 'World Z', units='m')
        self.plot.showGrid(x=True, y=True, alpha=.15)
        al.addWidget(self.plot, 1)
        self.tabs.addTab(analysis, 'Analysis')

        import vtkmodules.vtkInteractionStyle  # noqa: F401
        import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
        from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
        from vtkmodules.vtkRenderingCore import vtkRenderer
        self.vtk = QVTKRenderWindowInteractor(self)
        self.renderer = vtkRenderer()
        self.renderer.SetBackground(.122, .122, .122)
        self.vtk.GetRenderWindow().AddRenderer(self.renderer)
        self.tabs.addTab(self.vtk, '3D rays')

        review = QWidget()
        rl = QVBoxLayout(review)
        self.allow_drop = QCheckBox('允许在各支撑去除量限值内轴向下降')
        self.allow_drop.setChecked(True)
        rl.addWidget(self.allow_drop)
        row = QHBoxLayout()
        self.add_button(row, '计算支撑补偿', lambda: self.compute('compensation.solve'))
        self.add_button(row, '审核并保存新版本', self.approve)
        rl.addLayout(row)
        self.diff = QTextEdit()
        self.diff.setReadOnly(True)
        rl.addWidget(self.diff)
        self.tabs.addTab(review, 'Proposal review')

        settings = QWidget()
        sl = QVBoxLayout(settings)
        from axiraylab.gui_model import AgentChat, ModelSettings
        self.model_settings = ModelSettings(self)
        sl.addWidget(self.model_settings)
        self.runtime_text = QTextEdit()
        self.runtime_text.setReadOnly(True)
        self.runtime_text.setPlainText('本地模型：Qwen3.5-9B\n导入模型清单后可加载本地模型。')
        self.runtime_text.setMaximumHeight(130)
        sl.addWidget(self.runtime_text)
        row = QHBoxLayout()
        self.add_button(row, '探测本机硬件', self.probe)
        self.add_button(row, '导入本地模型清单', self.import_model)
        sl.addLayout(row)
        self.model_tab_index = self.tabs.addTab(settings, 'Model / runtime')

        preferences = QWidget()
        preferences_layout = QVBoxLayout(preferences)
        self.data_location = QLabel('正在读取用户数据位置…')
        self.data_location.setWordWrap(True)
        self.data_location.setTextFormat(Qt.TextFormat.PlainText)
        preferences_layout.addWidget(self.data_location)
        preferences_layout.addWidget(QLabel('默认项目目录（项目仍需手动打开）'))
        self.project_directory = QLineEdit()
        preferences_layout.addWidget(self.project_directory)
        self.add_button(preferences_layout, '选择默认项目目录', self.choose_project_directory)
        preferences_layout.addWidget(QLabel('本地模型清单（保存路径不会自动加载模型；留空清除）'))
        self.model_manifest = QLineEdit()
        preferences_layout.addWidget(self.model_manifest)
        self.add_button(preferences_layout, '选择模型清单', self.choose_model_manifest)
        self.save_settings_button = self.add_button(preferences_layout, '保存设置', self.save_settings)
        self.save_settings_button.setEnabled(False)
        self.add_button(preferences_layout, '重新读取设置', self.load_settings)
        preferences_layout.addStretch()
        self.tabs.addTab(preferences, '用户设置')

        neutral = QWidget()
        nl = QVBoxLayout(neutral)
        row = QHBoxLayout()
        self.channel = QComboBox()
        row.addWidget(QLabel('通道'))
        row.addWidget(self.channel)
        self.system_samples = QComboBox()
        self.system_samples.addItems(['16', '32', '64', '128'])
        self.system_samples.setCurrentText('32')
        row.addWidget(QLabel('瞳采样'))
        row.addWidget(self.system_samples)
        nl.addLayout(row)
        row = QHBoxLayout()
        self.add_button(row, '导入JSON处方提案', self.import_system)
        self.add_button(row, '导出处方', self.export_system)
        self.system_trace_button = self.add_button(row, '通用追迹', lambda: self.analyze_system('system.trace'))
        self.system_wave_button = self.add_button(row, '波前 / 远场 / 耦合', lambda: self.analyze_system('system.evaluate'))
        nl.addLayout(row)
        self.system_text = QTextEdit()
        self.system_text.setReadOnly(True)
        self.system_text.setMaximumHeight(150)
        nl.addWidget(self.system_text)
        form = QFormLayout()
        self.system_frame = QComboBox()
        form.addRow('局部枢轴坐标提案', self.system_frame)
        self.pose_fields = []
        for index, label in enumerate(('dx(m)', 'dy(m)', 'dz(m)', 'rx(rad)', 'ry(rad)', 'rz(rad)')):
            if index % 3 == 0:
                pose_row = QHBoxLayout()
                form.addRow(pose_row)
            widget = QDoubleSpinBox()
            widget.setDecimals(9)
            widget.setRange(-1., 1.)
            widget.setSingleStep(.000001)
            pose_row.addWidget(QLabel(label))
            pose_row.addWidget(widget)
            self.pose_fields.append(widget)
        nl.addLayout(form)
        self.add_button(nl, '生成坐标修改提案', self.propose_system_frame)
        self.wave_plot = pg.PlotWidget()
        self.wave_plot.setTitle('远场归一化强度 · 显示预览')
        self.wave_plot.setLabel('bottom', 'theta_x', units='rad')
        self.wave_plot.setLabel('left', 'theta_y', units='rad')
        nl.addWidget(self.wave_plot, 1)
        self.neutral_tab_index = self.tabs.insertTab(self.tabs.count()-1, neutral, '通用光路 / 波动')

        design = QWidget()
        dl = QVBoxLayout(design)
        dl.addWidget(QLabel('设计优化 · 参数与约束 · 优化结果'))
        row = QHBoxLayout()
        self.add_button(row, '载入定位示例', self.design_reference)
        self.add_button(row, '导入设计请求', self.design_import)
        self.design_button = self.add_button(row, '运行设计优化', self.run_design)
        dl.addLayout(row)
        row = QHBoxLayout()
        self.design_jobs = QComboBox()
        self.design_jobs.setMinimumWidth(120)
        row.addWidget(self.design_jobs)
        self.add_button(row, '暂停 / 保留候选', self.cancel)
        self.add_button(row, '读取检查点', self.show_design_checkpoint)
        self.add_button(row, '从检查点继续', self.resume_design)
        dl.addLayout(row)
        self.design_request = QTextEdit()
        self.design_request.setPlaceholderText('载入示例或导入设计请求；可编辑变量、边界、硬约束、软目标及相关场景。')
        self.design_request.setMaximumHeight(170)
        dl.addWidget(self.design_request)
        self.design_table = QTableWidget(0, 6)
        self.design_table.setHorizontalHeaderLabels(['变量 / 约束', '对象 / 通道', '参数 / 指标', '下界 / 方向', '上界 / 阈值', '单位'])
        self.design_table.setMaximumHeight(180)
        self.design_request.textChanged.connect(self.preview_design)
        dl.addWidget(self.design_table)
        self.design_plot = pg.PlotWidget()
        self.design_plot.setMaximumHeight(160)
        self.design_plot.setLabel('bottom', '实际通道评估次数')
        self.design_plot.setLabel('left', '归一化软目标')
        dl.addWidget(self.design_plot)
        self.design_summary = QTextEdit()
        self.design_summary.setReadOnly(True)
        dl.addWidget(self.design_summary)
        self.design_tab_index = self.tabs.insertTab(self.tabs.count()-1, design, 'Design / 公差')

        process = QWidget()
        pl = QVBoxLayout(process)
        pl.addWidget(QLabel('测量与补偿 · 状态估计 · 动作计算'))
        row = QHBoxLayout()
        self.add_button(row, '新建修配项目', self.new_compensation)
        self.add_button(row, '生成示例测量', self.reference_measurement)
        self.add_button(row, '预览测量JSON', self.preview_measurement)
        self.add_button(row, '确认导入测量', self.confirm_measurement)
        pl.addLayout(row)
        row = QHBoxLayout()
        self.add_button(row, '状态估计模板', self.estimate_template)
        self.add_button(row, '补偿动作模板', self.compensate_template)
        self.add_button(row, '导入计算请求', self.import_process_request)
        self.add_button(row, '建立补偿Agent计划', self.process_agent)
        pl.addLayout(row)
        row = QHBoxLayout()
        self.process_operation = QComboBox()
        self.process_operation.addItems(['state.estimate', 'compensate.solve', 'process.fit_bond', 'process.solve_tif',
                                         'measurement.compare', 'execution.record'])
        row.addWidget(self.process_operation)
        self.process_button = self.add_button(row, '运行当前计算', self.run_process)
        self.process_results = QComboBox()
        row.addWidget(self.process_results)
        self.add_button(row, '读取保存结果', self.load_process_result)
        pl.addLayout(row)
        self.process_input = QTextEdit()
        self.process_input.setPlaceholderText('导入计算请求，或从当前测量和估计结果生成模板。')
        self.process_input.setMinimumHeight(70)
        self.process_result_tabs = QTabWidget()
        self.process_summary = QTableWidget(0, 4)
        self.process_summary.setHorizontalHeaderLabels(['项目', '数值 / 状态', '单位', '说明'])
        self.process_summary.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.process_summary.horizontalHeader()
        for column in (0, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.process_result_tabs.addTab(self.process_summary, '结果摘要 / SI')
        self.process_output = QTextEdit()
        self.process_output.setReadOnly(True)
        self.process_result_tabs.addTab(self.process_output, '计算详情')
        self.process_splitter = QSplitter(Qt.Orientation.Vertical)
        self.process_splitter.setChildrenCollapsible(False)
        self.process_splitter.addWidget(self.process_input)
        self.process_splitter.addWidget(self.process_result_tabs)
        self.process_splitter.setStretchFactor(0, 0)
        self.process_splitter.setStretchFactor(1, 1)
        self.process_splitter.setSizes([115, 420])
        pl.addWidget(self.process_splitter, 1)
        self.process_tab_index = self.tabs.insertTab(self.tabs.count()-1, process, 'Compensate / 实测')
        self.measurement_preview = None
        self.process_refs = []

        from axiraylab.gui_integration import IntegrationPanel
        self.integration = IntegrationPanel(self)
        self.integration_tab_index = self.tabs.insertTab(self.tabs.count()-1, self.integration, '知识 / 证据')

        self.tree = QTreeWidget()
        self.tree.setMinimumWidth(150)
        self.tree.setHeaderLabel('项目 / 装配结构')
        agent = QWidget()
        agent.setObjectName('agentPanel')
        agent.setMinimumWidth(240)
        ag = QVBoxLayout(agent)
        agent_notice = QLabel('模型对话 · 计划与提案审核')
        agent_notice.setObjectName('muted')
        ag.addWidget(agent_notice)
        self.provider = QComboBox()
        self.provider.addItems(['REPLAY_TEST — 测试回放', 'QWEN_LOCAL', 'ONLINE_API — 在线 API'])
        self.provider.setCurrentIndex(1)
        ag.addWidget(self.provider)
        self.model_config_button = self.add_button(ag, '模型与 API 配置',
                                                  lambda: self.tabs.setCurrentIndex(self.model_tab_index))
        self.mode = QComboBox()
        self.mode.addItems(['Plan', 'Ask', 'Execute'])
        self.prompt = QTextEdit('请分析当前光路，形成三点支撑补偿提案。')
        self.prompt.setMaximumHeight(110)
        ag.addWidget(self.prompt)
        self.agent_tabs = QTabWidget()
        self.agent_chat = AgentChat(self)
        self.provider.currentIndexChanged.connect(self.agent_chat.clear)
        self.agent_tabs.addTab(self.agent_chat, '对话')
        task_panel = QWidget()
        task_layout = QVBoxLayout(task_panel)
        task_layout.addWidget(self.mode)
        row = QHBoxLayout()
        self.agent_start_button = self.add_button(row, '创建任务', self.agent_start)
        self.add_button(row, '确认 / 继续', self.agent_resume)
        task_layout.addLayout(row)
        row = QHBoxLayout()
        self.add_button(row, '刷新任务', self.agent_status)
        self.add_button(row, '取消任务', self.agent_cancel)
        task_layout.addLayout(row)
        self.agent_text = QTextEdit()
        self.agent_text.setReadOnly(True)
        self.agent_text.setPlaceholderText('任务状态与审核信息将在这里显示。\n\nQwen3.5-9B 尚未配置时，可使用中央工作区完成手动计算。')
        task_layout.addWidget(self.agent_text)
        self.agent_tabs.addTab(task_panel, '任务')
        ag.addWidget(self.agent_tabs)
        self.agent_dock = QDockWidget('AGENT · 智能助手', self)
        self.agent_dock.setWidget(agent)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.agent_dock)
        self.logs = QTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMinimumHeight(40)
        self.logs.setPlaceholderText('计算任务、操作记录与错误信息')
        self.log_dock = QDockWidget('输出 · 任务与证据', self)
        self.log_dock.setWidget(self.logs)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        cancel = QPushButton('取消计算')
        cancel.clicked.connect(self.cancel)
        self.statusBar().addPermanentWidget(cancel)
        self.statusBar().showMessage('就绪')
        from axiraylab.gui_fringe import BackendPanel, FringePanel
        self.settings_tab_index = self.tabs.count()-1
        self.backend_panel = BackendPanel(self)
        self.backend_tab_index = self.tabs.addTab(self.backend_panel, "计算模块")
        self.fringe_panel = FringePanel(self)
        self.fringe_tab_index = self.tabs.addTab(self.fringe_panel, "干涉分析")
        from axiraylab.gui_algorithms import AlgorithmPanel
        self.algorithm_panel = AlgorithmPanel(self)
        self.algorithm_tab_index = self.tabs.addTab(self.algorithm_panel, "传统算法库")
        from axiraylab.gui_workbench import finish_workbench
        finish_workbench(self)

    def add_button(self, layout, label, function):
        button = QPushButton(label)
        button.clicked.connect(function)
        if isinstance(layout, QVBoxLayout):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            layout.addWidget(button)
        return button

    def work(self, function, callback=None):
        worker = Work(function)
        self.workers.append(worker)
        worker.result.connect(callback or (lambda value: self.logs.append(details_json(value))))
        worker.error.connect(self.error)
        worker.job_started.connect(self.set_job)
        worker.finished.connect(lambda: self.statusBar().showMessage('就绪'))
        self.statusBar().showMessage('正在处理…')
        worker.start()
        return worker

    def error(self, message):
        self.logs.append('ERROR: '+message)
        self.statusBar().showMessage(message[:150])

    def set_job(self, job_id):
        self.active_job = job_id
        if self.design_jobs.findText(job_id) < 0:
            self.design_jobs.insertItem(0, job_id)
        self.design_jobs.setCurrentText(job_id)
        self.logs.append('Job accepted: '+job_id)

    def revision(self):
        return self.context['project']['active_revision'] if self.context else None

    def update_context(self, context):
        if self.context is None or (self.context['project']['id'], self.context['path']) != (context['project']['id'], context['path']):
            self.proposal_id = None
            self.diff.clear()
            self.process_summary.setRowCount(0)
            self.process_input.clear()
            self.process_output.clear()
        self.context = context
        self.fringe_panel.reset(context)
        self.integration.reset_project((context['project']['id'], context['path']))
        self.process_refs = context.get('p5_results', [])
        self.process_results.clear()
        self.process_results.addItems([x['operation']+' · '+x['job_id'] for x in self.process_refs])
        self.design_jobs.clear()
        self.design_jobs.addItems(context.get('design_jobs', []))
        project = context['project']
        self.project_heading.setText(f"{project['name'][:36]}  /  v{project['active_revision']}")
        self.project_heading.setToolTip(context['path'])
        model = project['snapshot']
        if model['schema_version'] == '2.0':
            self.project_label.setText(f"{project['name']} | revision {project['active_revision']} | 通用光路 v2")
            self.prescription.setRowCount(0)
            self.beta.setEnabled(False)
            self.system_text.setPlainText(details_json(model))
            selected = self.channel.currentText()
            self.channel.clear()
            self.channel.addItems([c['id'] for c in model['channels']])
            if selected in [c['id'] for c in model['channels']]:
                self.channel.setCurrentText(selected)
            self.system_frame.clear()
            self.system_frame.addItems([f['id'] for f in model['frames']])
            self.tree.clear()
            nodes = {'WORLD': QTreeWidgetItem(self.tree, ['WORLD'])}
            pending = list(model['frames'])
            while pending:
                for frame in pending[:]:
                    if frame['parent_id'] in nodes:
                        nodes[frame['id']] = QTreeWidgetItem(nodes[frame['parent_id']], [frame['id']])
                        pending.remove(frame)
            for surface in model['surfaces']:
                QTreeWidgetItem(nodes[surface['frame_id']], [surface['id']+' · '+surface['geometry']])
            self.tree.expandAll()
            proposals = [p for p in context['proposals'] if p['state'] == 'REVIEW_READY']
            if proposals:
                self.show_proposal(proposals[-1])
            return
        self.beta.setEnabled(True)
        self.project_label.setText(f"{project['name']}   |   revision {project['active_revision']}   |   {model['id']}")
        self.beta.setValue(model['beta_rad']*1e6)
        values = [('M1 beta', model['beta_rad'], 'rad · permitted edit'), ('Support pose [dz,rx,ry]', model['support_pose'], '[m,rad,rad]'),
                  ('Mount origin', model['frame']['translation_m'], 'm · fixed'), ('Pivot local', model['frame']['pivot_local_m'], 'm · fixed'),
                  ('Detector point', model['detector_point_m'], 'm · fixed'), ('Origin', model['origin'], '示例数据')]
        self.prescription.setRowCount(len(values))
        for row, values_row in enumerate(values):
            for col, value in enumerate(values_row):
                self.prescription.setItem(row,col,QTableWidgetItem(str(value)))
        self.prescription.resizeColumnsToContents()
        self.tree.clear()
        root = QTreeWidgetItem(self.tree, [project['name']])
        mount = QTreeWidgetItem(root,['M1 · 世界坐标系镜座'])
        QTreeWidgetItem(mount,['M1-FRONT · 45° plane'])
        QTreeWidgetItem(root,['Detector · X-normal plane'])
        self.tree.expandAll()
        proposals = [p for p in context['proposals'] if p['state']=='REVIEW_READY']
        if proposals:
            self.show_proposal(proposals[-1])

    def new_project(self):
        path, _ = QFileDialog.getSaveFileName(self,'新建单镜项目',self.default_project_directory(),'Project (*.olm)')
        if path:
            self.work(lambda w: self.client.call('project.create', {'path':path}), self.update_context)

    def new_system(self):
        path, _ = QFileDialog.getSaveFileName(self, '新建通用光路项目', self.default_project_directory(), 'Project (*.olm)')
        if path:
            self.work(lambda w: self.client.call('project.create_system', {'path': path}), self.update_context)

    def new_compensation(self):
        path = QFileDialog.getSaveFileName(self, '新建修配项目项目目录', self.default_project_directory())[0]
        if path:
            self.work(lambda w: self.client.call('project.create_compensation', {'path': path}), self.update_context)

    def reference_measurement(self):
        revision = self.revision()
        self.work(lambda w: self.client.call('measurement.reference', revision=revision), self.measurement_saved)

    def measurement_saved(self, value):
        self.process_output.setPlainText(details_json(value))
        self.process_result_tabs.setCurrentIndex(1)
        self.work(lambda w: self.client.call('project.get_context'), self.update_context)

    def preview_measurement(self):
        path, _ = QFileDialog.getOpenFileName(self, '预览标量测量', '', 'JSON (*.json)')
        if path:
            def preview(value):
                self.measurement_preview = (path, value['sha256'])
                self.process_output.setPlainText(details_json(value))
                self.process_result_tabs.setCurrentIndex(1)
            self.work(lambda w: self.client.call('measurement.preview', {'path': path}), preview)

    def confirm_measurement(self):
        if not self.measurement_preview:
            return self.error('请先预览测量文件、单位、标定和协方差')
        path, digest = self.measurement_preview
        revision = self.revision()
        self.work(lambda w: self.client.call('measurement.import', {'path': path, 'expected_sha256': digest}, revision), self.measurement_saved)

    def estimate_template(self):
        from axiraylab.contracts import ArtifactRef
        from axiraylab.measurement_examples import reference_estimate
        measurements = self.context.get('measurements', []) if self.context else []
        if not measurements:
            return self.error('请先导入测量或生成示例测量')
        ref = ArtifactRef.model_validate_json(json.dumps(measurements[-1]['ref']))
        self.process_operation.setCurrentText('state.estimate')
        self.process_input.setPlainText(reference_estimate(ref).model_dump_json(indent=2))

    def compensate_template(self):
        from axiraylab.contracts import ArtifactRef
        from axiraylab.measurement_examples import reference_compensate
        available = [x for x in self.process_refs if x['operation'] == 'state.estimate']
        if not available:
            return self.error('请先完成状态估计')
        ref = ArtifactRef.model_validate_json(json.dumps(available[0]['ref']))
        self.process_operation.setCurrentText('compensate.solve')
        self.process_input.setPlainText(reference_compensate(ref).model_dump_json(indent=2))

    def import_process_request(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入当前计算类型的请求', '', 'JSON (*.json)')
        if path:
            try:
                self.process_input.setPlainText(json.dumps(json.loads(Path(path).read_bytes()), ensure_ascii=False, indent=2))
            except Exception as exc:
                self.error(str(exc))

    def run_process(self):
        try:
            params = json.loads(self.process_input.toPlainText())
        except ValueError as exc:
            return self.error(str(exc))
        operation, revision = self.process_operation.currentText(), self.revision()
        def run(worker):
            accepted = self.client.call(operation, params, revision)
            if 'job_id' not in accepted:
                return {'calculation': accepted, 'proposal_id': None}
            worker.job_started.emit(accepted['job_id'])
            job = self.client.wait_job(accepted['job_id'])
            if job['state'] != 'SUCCEEDED':
                raise RuntimeError(job.get('error') or job['state'])
            return self.client.call('artifact.get', {'ref': job['result']})
        self.work(run, self.show_result)

    def load_process_result(self):
        index = self.process_results.currentIndex()
        if index >= 0:
            ref = self.process_refs[index]['ref']
            self.work(lambda w: self.client.call('artifact.get', {'ref': ref}), self.show_result)

    def process_agent(self):
        try:
            from axiraylab.process_contracts import CompensateRequest
            request = CompensateRequest.model_validate_json(self.process_input.toPlainText()).model_dump(mode='json')
        except Exception as exc:
            return self.error('先载入补偿请求：'+str(exc))
        params = {'prompt': self.prompt.toPlainText(), 'permission_mode': self.mode.currentText(),
                  'provider': 'REPLAY_TEST' if self.provider.currentIndex() == 0 else 'QWEN_LOCAL', 'compensate_request': request}
        def start(worker):
            estimated = self.client.call('artifact.get', {'ref': request['estimate_ref']})['calculation']
            return self.client.call('agent.start', dict(params, estimate_request=estimated['request']))
        self.work(start, self.show_agent)

    def import_system(self):
        path, _ = QFileDialog.getOpenFileName(self, '中性处方JSON', '', 'JSON (*.json)')
        if path:
            revision = self.revision()
            self.work(lambda w: self.client.call('system.import', {'path': path}, revision), self.show_proposal)

    def export_system(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出中性处方', '', 'JSON (*.json)')
        if path:
            def exported(result):
                Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
                self.logs.append('已导出处方：'+path)
            self.work(lambda w: self.client.call('system.export'), exported)

    def propose_system_frame(self):
        values = [w.value() for w in self.pose_fields]
        params = {'frame_id': self.system_frame.currentText(), 'translation_local_m': values[:3],
                  'rotation_local_rad': values[3:]}
        revision = self.revision()
        self.work(lambda w: self.client.call('system.frame_patch', params, revision), self.show_proposal)

    def analyze_system(self, method):
        params = {'channel_id': self.channel.currentText(), 'samples': int(self.system_samples.currentText())}
        revision = self.revision()
        def run(worker):
            accepted = self.client.call(method, params, revision)
            worker.job_started.emit(accepted['job_id'])
            job = self.client.wait_job(accepted['job_id'])
            if job['state'] != 'SUCCEEDED':
                raise RuntimeError(job.get('error') or job['state'])
            return self.client.call('artifact.get', {'ref': job['result']})
        self.work(run, self.show_result)

    def design_reference(self):
        try:
            from axiraylab.design_examples import reference_design
            from axiraylab.optical_contracts import OpticalSystem
            system = OpticalSystem.model_validate_json(json.dumps(self.context['project']['snapshot']))
            self.design_request.setPlainText(reference_design(system).model_dump_json(indent=2))
        except Exception as exc:
            self.error(str(exc))

    def preview_design(self):
        try:
            value = json.loads(self.design_request.toPlainText())
            rows = [(v['id'], v['object_id'], v['parameter_path'], v['lower'], v['upper'], v['unit']) for v in value['variables']]
            rows += [(r['id'], r['channel_id'], r['metric'], r['sense'], r['limit'], r['unit'])
                     for r in value['requirements']['hard_constraints']]
            self.design_table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    item = QTableWidgetItem(str(value))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.design_table.setItem(i, j, item)
            self.design_table.resizeColumnsToContents()
        except (ValueError, KeyError, TypeError):
            self.design_table.setRowCount(0)

    def design_import(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入设计请求', '', 'JSON (*.json)')
        if path:
            try:
                from axiraylab.design_contracts import DesignOptimizationRequest
                value = DesignOptimizationRequest.model_validate_json(Path(path).read_bytes())
                self.design_request.setPlainText(value.model_dump_json(indent=2))
            except Exception as exc:
                self.error(str(exc))

    def run_design(self):
        try:
            from axiraylab.design_contracts import DesignOptimizationRequest
            params = DesignOptimizationRequest.model_validate_json(self.design_request.toPlainText()).model_dump(mode='json')
        except Exception as exc:
            return self.error(str(exc))
        revision = self.revision()
        def run(worker):
            accepted = self.client.call('design.optimize', params, revision)
            worker.job_started.emit(accepted['job_id'])
            job = self.client.wait_job(accepted['job_id'])
            if job['state'] != 'SUCCEEDED':
                raise RuntimeError(job.get('error') or job['state'])
            return self.client.call('artifact.get', {'ref': job['result']})
        self.work(run, self.show_result)

    def show_design_checkpoint(self):
        if self.design_jobs.currentText():
            job = self.design_jobs.currentText()
            self.work(lambda w: self.client.call('design.checkpoint', {'job_id': job}),
                      lambda r: self.design_summary.setPlainText(details_json(r)))

    def resume_design(self):
        if not self.design_jobs.currentText():
            return self.error('尚未选择设计作业')
        job, revision = self.design_jobs.currentText(), self.revision()
        def run(worker):
            accepted = self.client.call('design.resume', {'job_id': job}, revision)
            worker.job_started.emit(accepted['job_id'])
            finished = self.client.wait_job(accepted['job_id'])
            if finished['state'] != 'SUCCEEDED':
                raise RuntimeError(finished.get('error') or finished['state'])
            return self.client.call('artifact.get', {'ref': finished['result']})
        self.work(run, self.show_result)

    def open_project(self):
        path = QFileDialog.getExistingDirectory(self,'Open project directory',self.default_project_directory())
        if path:
            self.work(lambda w: self.client.call('project.open', {'path':path}), self.update_context)

    def save_project(self):
        self.work(lambda w: self.client.call('project.save'))

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self,'Save as directory',self.default_project_directory(),'Project (*.olm)')
        if path:
            self.work(lambda w: self.client.call('project.save_as', {'path':path}))

    def close_project(self):
        def done(_):
            self.context = None
            self.fringe_panel.reset(None)
            self.integration.reset_project(None)
            self.process_summary.setRowCount(0)
            self.proposal_id = None
            self.tree.clear()
            self.prescription.setRowCount(0)
            self.diff.clear()
            self.project_label.setText('从顶部“新建项目”或“打开项目”开始。')
            self.project_heading.setText('AXIRAYLAB  /  尚未打开项目')
            self.project_heading.setToolTip('')
        self.work(lambda w: self.client.call('project.close'), done)

    def propose_edit(self):
        value, revision = self.beta.value()*1e-6, self.revision()
        self.work(lambda w: self.client.call('model.propose_patch', {'beta_rad':value}, revision), self.show_proposal)

    def show_proposal(self, proposal):
        self.proposal_id = proposal['id']
        current = self.context['project']['snapshot'] if self.context else proposal['candidate']
        candidate = proposal['candidate']
        if candidate['schema_version'] == '2.0':
            self.diff.setPlainText('光路变更提案 · 审核后保存为新版本\n'+details_json(
                {'base_revision': proposal['base_revision'], 'before': current,
                 'candidate': candidate, 'evidence': proposal['evidence']}))
            self.tabs.setCurrentIndex(3)
            return
        lines = [f"Proposal {proposal['id']}", f"Base revision: {proposal['base_revision']}    State: {proposal['state']}",
                 '',
                 f"Mirror beta: {current['beta_rad']*1e6:.6f} → {candidate['beta_rad']*1e6:.6f} µrad"]
        for i,(label,scale,unit) in enumerate([('Axial displacement',1e9,'nm'),('Support rotation X',1e6,'µrad'),('Support rotation Y',1e6,'µrad')]):
            old,new=current['support_pose'][i]*scale,candidate['support_pose'][i]*scale
            lines.append(f'{label}: {old:.6f} → {new:.6f} {unit}    Δ {new-old:+.6f} {unit}')
        if self.last_result and self.last_result.get('proposal_id') == proposal['id']:
            calc=self.last_result['calculation']
            lines += ['', 'Support removal A / B / C (nm): '+', '.join(f'{v*1e9:.6f}' for v in calc['removal_m']),
                      f"Solver success: {calc['solver_success']}    Geometry feasible: {calc['feasible']}",
                      '光学评估：待配置验收判据']
        lines += ['', 'Evidence SHA-256: '+proposal['evidence']['hash'],
                  'Approval becomes invalid when the source snapshot or dependencies change.']
        self.diff.setPlainText('\n'.join(lines))

    def compute(self, method):
        revision = self.revision()
        params = {'allow_axial_drop':self.allow_drop.isChecked()} if method == 'compensation.solve' else {}
        def run(worker):
            accepted = self.client.call(method, params, revision)
            worker.job_started.emit(accepted['job_id'])
            job = self.client.wait_job(accepted['job_id'])
            if job['state'] != 'SUCCEEDED':
                raise RuntimeError(job.get('error') or job['state'])
            return self.client.call('artifact.get', {'ref':job['result']})
        self.work(run, self.show_result)

    def show_result(self, result):
        self.last_result = result
        calc = result['calculation']
        if calc.get('kind') in ('STATE_ESTIMATE', 'COMPENSATE_RESULT', 'TIF_REFERENCE', 'REMEASUREMENT_COMPARISON', 'EXECUTION_RECORD') or 'coefficients' in calc:
            from axiraylab.evidence import describe_result
            overview = describe_result(result)
            def display(value):
                if isinstance(value, float):
                    return format(value, '.9g')
                if isinstance(value, (list, tuple)):
                    return '['+', '.join(display(x) for x in value)+']'
                return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            rows = summary_rows(overview)
            self.process_summary.setRowCount(len(rows))
            for row, item in enumerate(rows):
                for col, key in enumerate(('name', 'value', 'unit', 'note')):
                    value = item[key]
                    self.process_summary.setItem(row, col, QTableWidgetItem(display(value)))
            self.process_summary.resizeRowsToContents()
            self.process_result_tabs.setCurrentIndex(0)
            summary = {k: v for k, v in calc.items() if k not in ('estimated_snapshot', 'candidate', 'predicted_final')}
            self.process_output.setPlainText(details_json(summary))
            self.logs.append('计算完成：'+str(display_value(calc.get('gate', calc.get('solver_status', calc.get('accepted'))))))
            if result.get('proposal_id'):
                self.proposal_id = result['proposal_id']
            self.work(lambda w: self.client.call('project.get_context'), self.update_context)
            self.tabs.setCurrentIndex(self.process_tab_index)
            return
        if calc.get('kind') == 'DESIGN_RESULT':
            summary = {k: calc[k] for k in ('termination', 'evaluations', 'elapsed_s', 'feasible', 'diff', 'uncovered')}
            summary['validated_candidate_count'] = sum(c['validation']['feasible'] for c in calc['candidates'])
            summary['candidates'] = calc['candidates']
            self.design_summary.setPlainText(details_json(summary))
            self.design_plot.clear()
            self.design_plot.plot([h['evaluations'] for h in calc['history']], [h['objective'] for h in calc['history']],
                                  pen=pg.mkPen('#68bdd0', width=2))
            self.logs.append(f"Design: {calc['termination']}；实际评估 {calc['evaluations']}；求解可行 {calc['feasible']}")
            if result.get('proposal_id'):
                self.proposal_id = result['proposal_id']
                self.work(lambda w: self.client.call('project.get_context'), self.update_context)
            self.tabs.setCurrentIndex(self.design_tab_index)
            return
        if 'channel_id' in calc:
            rows = [('接收功率', calc['received_power_w'], 'W'), ('透过率', calc['transmission'], '1'),
                    ('几何质心', calc['centroid_m'], 'm')]
            wave = calc.get('wave')
            if wave:
                rows += [(name, wave[name], unit) for name, unit in (
                    ('pupil_power_w', 'W'), ('far_power_w', 'W'), ('mode_coupling', '1'),
                    ('coupled_power_w', 'W'), ('centroid_rad', 'rad'), ('mapping_relative_power_error', '1'))]
                import numpy as np
                self.wave_plot.clear()
                image = pg.ImageItem(np.asarray(wave['far_preview']), axisOrder='row-major')
                theta = wave['preview_theta_rad']
                step = theta[1]-theta[0]
                image.setRect(QRectF(theta[0]-step/2, theta[0]-step/2, step*len(theta), step*len(theta)))
                self.wave_plot.addItem(image)
                self.wave_plot.setAspectLocked(True)
            self.result_table.setRowCount(len(rows))
            for i, (name, value, unit) in enumerate(rows):
                for j, cell in enumerate((name, str(value), '', unit+' / INCONCLUSIVE')):
                    self.result_table.setItem(i, j, QTableWidgetItem(cell))
            self.plot.clear()
            preview = calc['ray_preview_m']
            for ray in zip(*preview):
                self.plot.plot([p[0] for p in ray], [p[2] for p in ray], pen=pg.mkPen('#68bdd0'))
            if preview:
                self.draw_3d([p[len(p)//2] for p in preview])
            self.system_text.setPlainText(details_json({k: v for k, v in calc.items() if k not in ('ray_preview_m', 'wave')}))
            self.tabs.setCurrentIndex(self.neutral_tab_index if wave else 1)
            self.logs.append('真实通用计算：'+calc['engine_version']+(' / '+wave['engine_version'] if wave else ''))
            return
        after = calc.get('after',calc)
        before = calc.get('before',after)
        self.result_table.setRowCount(len(after['metrics']))
        for i,(b,a) in enumerate(zip(before['metrics'],after['metrics'])):
            for j,value in enumerate([a['id'],format(b['value_si'],'.12g'),format(a['value_si'],'.12g'),a['unit_si']+' / '+a['assessment']]):
                self.result_table.setItem(i,j,QTableWidgetItem(value))
        self.result_table.resizeColumnsToContents()
        self.plot.clear()
        for trace,color in [(before,'#edb663'),(after,'#68bdd0')]:
            points = trace['points_m']
            self.plot.plot([p[0] for p in points],[p[2] for p in points],pen=pg.mkPen(color,width=2),symbol='o')
        self.draw_3d(after['points_m'])
        if result.get('proposal_id'):
            self.proposal_id = result['proposal_id']
            self.diff.setPlainText(details_json(calc))
            self.work(lambda w: self.client.call('project.get_context'), self.update_context)
        self.logs.append('计算完成：'+after['engine_version']+'；数据来源：示例数据')
        self.tabs.setCurrentIndex(1)

    def draw_3d(self, points):
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkPolyLine
        from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
        pts = vtkPoints()
        line = vtkPolyLine()
        line.GetPointIds().SetNumberOfIds(len(points))
        for i,point in enumerate(points):
            pts.InsertNextPoint(*point)
            line.GetPointIds().SetId(i,i)
        cells = vtkCellArray()
        cells.InsertNextCell(line)
        data = vtkPolyData()
        data.SetPoints(pts)
        data.SetLines(cells)
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(data)
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(.35,.8,.9)
        actor.GetProperty().SetLineWidth(3)
        self.renderer.RemoveAllViewProps()
        self.renderer.AddActor(actor)
        self.renderer.ResetCamera()
        self.vtk.GetRenderWindow().Render()

    def approve(self):
        if not self.proposal_id:
            return self.error('No proposal selected')
        if QMessageBox.question(self,'保存新版本','确认应用当前提案并保存为新版本？') != QMessageBox.StandardButton.Yes:
            return
        proposal, revision = self.proposal_id, self.revision()
        def run(w):
            a = self.client.call('proposal.approve', {'proposal_id':proposal}, revision)
            self.client.call('project.commit_patch', {'approval_id':a['id']}, revision)
            return self.client.call('project.get_context')
        self.work(run,self.update_context)

    def cancel(self):
        if self.active_job:
            job = self.active_job
            self.work(lambda w: self.client.call('job.cancel', {'job_id':job}))

    def probe(self):
        self.work(lambda w: self.client.call('runtime.status'), lambda r:self.runtime_text.setPlainText(json.dumps(r,ensure_ascii=False,indent=2)))

    def import_model(self):
        selected = self.user_settings['model_manifest'] if self.user_settings else ''
        path,_ = QFileDialog.getOpenFileName(self,'Local model manifest',selected or '','JSON (*.json)')
        if path:
            self.work(lambda w: self.client.call('runtime.import', {'path':path}, timeout=420),
                lambda r:self.runtime_text.setPlainText(json.dumps(r,ensure_ascii=False,indent=2)))

    def default_project_directory(self):
        return (self.user_settings['project_directory'] or '') if self.user_settings else ''

    def load_settings(self):
        self.work(lambda w: self.client.call('settings.get'), self.show_settings)

    def show_settings(self, result):
        self.user_settings = result['settings']
        paths = result['paths']
        self.data_location.setText(f"用户数据：{paths['root']}\n模式：{paths['source']}\n{paths['warning'] or ''}")
        self.project_directory.setText(self.user_settings['project_directory'] or '')
        self.model_manifest.setText(self.user_settings['model_manifest'] or '')
        self.save_settings_button.setEnabled(True)
        self.logs.append(f"用户设置已读取，revision={self.user_settings['revision']}")

    def choose_project_directory(self):
        path = QFileDialog.getExistingDirectory(self, '默认项目目录', self.project_directory.text())
        if path:
            self.project_directory.setText(path)

    def choose_model_manifest(self):
        path, _ = QFileDialog.getOpenFileName(self, '本地模型清单', self.model_manifest.text(), 'JSON (*.json)')
        if path:
            self.model_manifest.setText(path)

    def save_settings(self):
        if self.user_settings is None:
            return self.error('请先成功读取设置')
        params = {'expected_revision': self.user_settings['revision'],
                  'project_directory': self.project_directory.text().strip() or None,
                  'model_manifest': self.model_manifest.text().strip() or None}
        self.work(lambda w: self.client.call('settings.save', params), self.show_settings)

    def agent_start(self):
        params = {'prompt':self.prompt.toPlainText(), 'permission_mode':self.mode.currentText(),
                  'provider':self.selected_provider()}
        self.work(lambda w:self.client.call('agent.start',params, timeout=135),self.show_agent)

    def selected_provider(self):
        return ('REPLAY_TEST', 'QWEN_LOCAL', 'ONLINE_API')[self.provider.currentIndex()]

    def show_agent(self,state):
        self.agent_tabs.setCurrentIndex(1)
        self.agent_id = state['run_id']
        self.agent_text.setPlainText(details_json(state))
        if state.get('proposal_id'):
            self.proposal_id = state['proposal_id']
            self.work(lambda w:self.client.call('proposal.compare',{'proposal_id':state['proposal_id']}),self.show_proposal)

    def agent_status(self):
        if self.agent_id:
            self.work(lambda w:self.client.call('agent.status',{'run_id':self.agent_id}),self.show_agent)

    def agent_cancel(self):
        if self.agent_id:
            run_id=self.agent_id
            self.work(lambda w:self.client.call('agent.cancel',{'run_id':run_id}),self.show_agent)

    def agent_resume(self):
        if not self.agent_id:
            return
        run_id, revision = self.agent_id,self.revision()
        if QMessageBox.question(self,'确认任务步骤','确认当前显示的计划或提案并继续？') != QMessageBox.StandardButton.Yes:
            return
        def resume(w):
            state = self.client.call('agent.status',{'run_id':run_id})
            approval = None
            if state['state']=='PROPOSAL_REVIEW':
                approval = self.client.call('proposal.approve',{'proposal_id':state['proposal_id']},revision)['id']
            return self.client.call('agent.resume',{'run_id':run_id,'confirmed':True,'approval_id':approval})
        self.work(resume,self.show_agent)

    def closeEvent(self,event):
        self.client.close()
        for worker in self.workers:
            worker.wait(10000)
        self.vtk.Finalize()
        event.accept()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fringe-smoke', type=Path)
    parser.add_argument('--fringe-reopen', type=Path)
    parser.add_argument('--algorithm-smoke', action='store_true')
    parser.add_argument('--smoke', type=Path)
    parser.add_argument('--system-smoke', type=Path)
    parser.add_argument('--design-smoke', type=Path)
    parser.add_argument('--compensate-smoke', type=Path)
    parser.add_argument('--integration-smoke', type=Path)
    parser.add_argument('--online-smoke', type=Path)
    parser.add_argument('--history-smoke', type=Path)
    parser.add_argument('--evidence', type=Path)
    args,_ = parser.parse_known_args()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('AxiRayLab')
    window = Window()
    window.show()
    if args.fringe_smoke or args.fringe_reopen:
        from axiraylab.gui_fringe import run_smoke
        run_smoke(window, args.fringe_smoke or args.fringe_reopen, args.evidence,
                  bool(args.fringe_reopen), args.algorithm_smoke)
    if args.online_smoke or args.history_smoke:
        from axiraylab.gui_model import run_online_smoke
        run_online_smoke(window, args.online_smoke or args.history_smoke, resume=bool(args.history_smoke))
    if args.smoke or args.system_smoke or args.design_smoke or args.compensate_smoke or args.integration_smoke:
        from axiraylab.cli import (
            compensate_workflow,
            design_workflow,
            integration_workflow,
            reference_workflow,
            system_workflow,
        )
        args.evidence.mkdir(parents=True,exist_ok=True)
        def completed(result):
            window.update_context(result['reopened'])
            if args.design_smoke:
                window.design_request.setPlainText(json.dumps(result['request'], ensure_ascii=False, indent=2))
            if args.compensate_smoke or args.integration_smoke:
                window.process_operation.setCurrentText('compensate.solve')
                window.process_input.setPlainText(json.dumps(result['request'], ensure_ascii=False, indent=2))
            window.show_result(result['compensate'] if args.compensate_smoke or args.integration_smoke else (result['design'] if args.design_smoke else
                               (result['analysis'] if args.system_smoke else result['compensation'])))
            (args.evidence/'gui-workflow.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            def capture():
                if args.integration_smoke:
                    window.grab().save(str(args.evidence/'compensate.png'))
                    window.tabs.setCurrentIndex(window.integration_tab_index)
                    window.integration.setCurrentIndex(1)
                    window.integration.query.setText('支撑去除 system.trace')
                    window.integration.show_search(result['knowledge'])
                    def knowledge_capture():
                        window.grab().save(str(args.evidence/'knowledge.png'))
                        window.integration.setCurrentIndex(2)
                        window.integration.display(result['report'])
                        QTimer.singleShot(500, finish)
                    QTimer.singleShot(500, knowledge_capture)
                else:
                    finish()
            def finish():
                window.grab().save(str(args.evidence/'gui.png'))
                window.close()
                app.quit()
            QTimer.singleShot(1500,capture)
        def failed(message):
            (args.evidence/'gui-error.txt').write_text(message,encoding='utf-8')
            window.close()
            app.exit(1)
        def start():
            function = integration_workflow if args.integration_smoke else (compensate_workflow if args.compensate_smoke else
                        (design_workflow if args.design_smoke else (system_workflow if args.system_smoke else reference_workflow)))
            worker = window.work(lambda w:function(window.client,args.integration_smoke or args.compensate_smoke or args.design_smoke or args.system_smoke or args.smoke),completed)
            worker.error.connect(failed)
        QTimer.singleShot(500,start)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
