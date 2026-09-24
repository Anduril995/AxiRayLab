"""工作台导航与显示组件；保留原页面索引和 Service 调用入口。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDockWidget,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from axiraylab.branding import app_icon, show_about
from axiraylab.gui_theme import COLORS, code_font


def setup_menus(window):
    menu = window.menuBar().addMenu('文件(&F)')
    new_menu = menu.addMenu('新建项目')
    for label, callback in [('通用光路', window.new_system), ('修配项目', window.new_compensation),
                            ('单镜项目', window.new_project)]:
        new_menu.addAction(label, callback)
    menu.addSeparator()
    toolbar = window.addToolBar('项目工具栏')
    toolbar.setMovable(False)
    toolbar.setObjectName('projectToolbar')
    brand = QToolButton()
    brand.setObjectName('brandButton')
    brand.setIcon(app_icon())
    brand.setText('AxiRayLab')
    brand.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    brand.setToolTip('关于 AxiRayLab')
    brand.clicked.connect(lambda: show_about(window))
    toolbar.addWidget(brand)
    toolbar.addSeparator()
    new_button = QToolButton()
    new_button.setText('新建项目')
    new_button.setMenu(new_menu)
    new_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    toolbar.addWidget(new_button)
    for label, callback, shortcut, visible in [
        ('打开项目…', window.open_project, QKeySequence.StandardKey.Open, True),
        ('保存', window.save_project, QKeySequence.StandardKey.Save, True),
        ('另存为…', window.save_as, QKeySequence.StandardKey.SaveAs, False),
        ('关闭项目', window.close_project, None, False),
    ]:
        action = QAction(label, window)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        menu.addAction(action)
        if visible:
            toolbar.addAction(action)
    spacer = QWidget()
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    toolbar.addWidget(spacer)
    window.project_heading = QLabel('AXIRAYLAB  /  尚未打开项目')
    window.project_heading.setObjectName('muted')
    window.project_heading.setMinimumWidth(0)
    window.project_heading.setMaximumWidth(420)
    window.project_heading.setTextFormat(Qt.TextFormat.PlainText)
    toolbar.addWidget(window.project_heading)
    window.view_menu = window.menuBar().addMenu('视图(&V)')
    help_menu = window.menuBar().addMenu('帮助(&H)')
    help_menu.addAction('关于 AxiRayLab', lambda: show_about(window))


def _disclosure(layout, content, text):
    """处方原文按需展开；隐藏只作用于控件，不改变处方和编辑值。"""
    position = layout.indexOf(content)
    button = QToolButton()
    button.setObjectName('disclosure')
    button.setText(text)
    button.setCheckable(True)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setArrowType(Qt.ArrowType.RightArrow)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    def toggle(expanded):
        content.setVisible(expanded)
        button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
    button.toggled.connect(toggle)
    layout.insertWidget(position, button)
    content.hide()
    return button


def finish_workbench(window):
    window.system_details = _disclosure(window.system_text.parentWidget().layout(), window.system_text, '查看完整光路处方 · JSON')
    # 请求、变量表和图表分别占据明确区域，避免所有文本同时挤占结果空间。
    design_layout = window.design_request.parentWidget().layout()
    for widget in (window.design_request, window.design_table, window.design_plot, window.design_summary):
        design_layout.removeWidget(widget)
        widget.setMaximumHeight(16777215)
    inputs = QTabWidget()
    inputs.addTab(window.design_table, '变量与约束')
    inputs.addTab(window.design_request, '编辑请求 · JSON')
    outputs = QTabWidget()
    outputs.addTab(window.design_plot, '优化收敛')
    outputs.addTab(window.design_summary, '计算证据')
    window.design_splitter = QSplitter(Qt.Orientation.Vertical)
    window.design_splitter.setChildrenCollapsible(False)
    window.design_splitter.addWidget(inputs)
    window.design_splitter.addWidget(outputs)
    window.design_splitter.setSizes([210, 310])
    design_layout.addWidget(window.design_splitter, 1)

    pages = [
        (window.fringe_tab_index, "干涉分析"), (window.algorithm_tab_index, "传统算法库"),
        (window.backend_tab_index, "计算模块"),
        (window.neutral_tab_index, '光路与波动'),
        (window.design_tab_index, 'Design · 设计优化'),
        (window.process_tab_index, 'Compensate · 实测修配'),
        (3, '提案审核'), (1, '分析结果'), (2, '三维光线'), (0, '单镜处方'),
        (window.integration_tab_index, '知识与证据'), (window.model_tab_index, '模型与 API'),
        (window.settings_tab_index, '用户设置'),
    ]
    window.navigation = QListWidget()
    window.navigation.setObjectName('navigation')
    window.navigation.setAccessibleName('工作区导航')
    window.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    for index, label in pages:
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, index)
        window.navigation.addItem(item)
        window.tabs.setTabText(index, label)
        action = window.view_menu.addAction(label)
        action.triggered.connect(lambda checked=False, page=index: window.tabs.setCurrentIndex(page))
    window.navigation.setFixedHeight(window.navigation.sizeHintForRow(0) * len(pages) + 8)
    sidebar = QWidget()
    sidebar.setObjectName('sidebar')
    sidebar.setMinimumWidth(190)
    layout = QVBoxLayout(sidebar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(window.navigation)
    heading = QLabel('资源管理器')
    heading.setObjectName('sidebarHeading')
    layout.addWidget(heading)
    window.tree.setObjectName('projectTree')
    window.tree.setHeaderHidden(True)
    window.tree.setIndentation(14)
    layout.addWidget(window.tree, 1)
    window.project_dock = QDockWidget('工作区', window)
    window.project_dock.setWidget(sidebar)
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, window.project_dock)
    window.navigation.currentItemChanged.connect(
        lambda item, previous: window.tabs.setCurrentIndex(item.data(Qt.ItemDataRole.UserRole)) if item else None)
    def sync_page(index):
        window.section_title.setText(window.tabs.tabText(index))
        for row in range(window.navigation.count()):
            if window.navigation.item(row).data(Qt.ItemDataRole.UserRole) == index:
                window.navigation.setCurrentRow(row)
                break
    window.tabs.currentChanged.connect(sync_page)
    sync_page(window.tabs.currentIndex())

    window.view_menu.addSeparator()
    for dock, name in [(window.project_dock, 'projectDock'), (window.agent_dock, 'agentDock'), (window.log_dock, 'logDock')]:
        dock.setObjectName(name)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        window.view_menu.addAction(dock.toggleViewAction())
    def restore_layout():
        for dock, area in [(window.project_dock, Qt.DockWidgetArea.LeftDockWidgetArea),
                           (window.agent_dock, Qt.DockWidgetArea.RightDockWidgetArea),
                           (window.log_dock, Qt.DockWidgetArea.BottomDockWidgetArea)]:
            window.addDockWidget(area, dock)
            dock.show()
        window.resizeDocks([window.project_dock, window.agent_dock], [210, 280], Qt.Orientation.Horizontal)
        window.resizeDocks([window.log_dock], [95], Qt.Orientation.Vertical)
    window.view_menu.addAction('恢复默认布局', restore_layout)
    restore_layout()

    for button in (window.trace_button, window.system_trace_button, window.design_button,
                   window.process_button, window.agent_start_button, window.save_settings_button,
                   window.integration.search_button, window.agent_chat.send_button, window.model_settings.save_button):
        button.setProperty('primary', True)
        button.style().unpolish(button)
        button.style().polish(button)
    for combo in window.findChildren(QComboBox):
        # 长任务 ID 不撑宽整个窗口；完整值仍可在下拉列表与提示中查看。
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.currentTextChanged.connect(combo.setToolTip)
        combo.setToolTip(combo.currentText())
    for label in window.findChildren(QLabel):
        if label not in (window.section_title, window.project_heading) and label.objectName() != 'notice':
            label.setWordWrap(True)
    for table in window.findChildren(QTableWidget):
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(29)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setShowGrid(False)
        table.horizontalHeader().setMinimumSectionSize(55)
    window.design_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    window.design_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    window.process_summary.setMinimumHeight(170)
    for editor in window.findChildren(QTextEdit) + window.findChildren(QPlainTextEdit):
        editor.setFont(code_font())
        editor.setMinimumWidth(60)
    window.prompt.setFont(window.font())
    window.agent_chat.transcript.setFont(window.font())
    for plot in (window.plot, window.wave_plot, window.design_plot):
        plot.setMinimumSize(120, 120)
        plot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        plot.setBackground(COLORS['canvas'])
        for axis in ('left', 'bottom'):
            plot.getAxis(axis).setPen(COLORS['border'])
            plot.getAxis(axis).setTextPen(COLORS['muted'])
    # 较小窗口可滚动访问表单，不压缩输入控件或丢失按钮。
    window.tabs.blockSignals(True)
    for index in range(window.tabs.count()):
        page = window.tabs.widget(index)
        # 图表和分隔条本身可伸缩；外套滚动区会将其当前尺寸当作页面首选高度。
        if index not in (window.integration_tab_index, window.model_tab_index, window.settings_tab_index):
            continue
        title = window.tabs.tabText(index)
        window.tabs.removeTab(index)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        window.tabs.insertTab(index, scroll, title)
    window.tabs.blockSignals(False)
    window.tabs.setCurrentIndex(0)
    sync_page(0)
    window.tabs.tabBar().hide()
