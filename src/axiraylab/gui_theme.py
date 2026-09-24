"""原生 Qt 工作台主题；颜色和字体仅影响显示，不参与数值或项目存储。"""
from PySide6.QtCore import QTemporaryDir
from PySide6.QtGui import QColor, QFont, QPainter, QPalette
from PySide6.QtWidgets import QApplication, QStyle

COLORS = {
    'canvas': '#1f1f1f', 'panel': '#181818', 'input': '#252526',
    'border': '#343434', 'text': '#cccccc', 'muted': '#9d9d9d',
    'accent': '#0078d4', 'selection': '#264f78', 'hover': '#2b2d2e',
}


def code_font():
    font = QFont()
    font.setFamilies(['Cascadia Code', 'Consolas', 'Microsoft YaHei UI'])
    font.setPointSizeF(9.5)
    return font


def apply_theme():
    """Fusion 和显式调色板保证弹出菜单、禁用文字及原生箭头一致。"""
    app = QApplication.instance()
    app.setStyle('Fusion')
    font = QFont()
    font.setFamilies(['Segoe UI', 'Microsoft YaHei UI', 'Microsoft YaHei'])
    font.setPointSizeF(10)
    app.setFont(font)
    palette = QPalette()
    roles = {
        'Window': 'canvas', 'WindowText': 'text', 'Base': 'canvas',
        'AlternateBase': 'input', 'Text': 'text', 'Button': 'input',
        'ButtonText': 'text', 'Highlight': 'selection', 'HighlightedText': 'text',
        'ToolTipBase': 'input', 'ToolTipText': 'text', 'PlaceholderText': 'muted',
        'Light': 'border', 'Mid': 'border', 'Dark': 'panel',
    }
    for role, color in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(COLORS[color]))
    for role in ('Text', 'ButtonText', 'WindowText'):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor('#747474'))
    app.setPalette(palette)
    # 使用 Qt 自带图标，避免定制下拉区域后原生箭头消失；临时资源随应用释放。
    if not hasattr(app, '_theme_icons'):
        app._theme_icons = QTemporaryDir()
    arrow = app._theme_icons.filePath('down.png')
    pixmap = app.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown).pixmap(16, 16)
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(COLORS['text']))
    painter.end()
    pixmap.save(arrow)
    app.setStyleSheet(STYLESHEET + f'QComboBox::down-arrow {{ image: url("{arrow}"); width: 12px; height: 12px; }}')


STYLESHEET = """
QWidget { color: #cccccc; }
QMainWindow, QDialog { background: #1f1f1f; }
QMainWindow::separator { background: #181818; width: 4px; height: 4px; }
QMainWindow::separator:hover { background: #0078d4; }
QMenuBar, QToolBar, QStatusBar { background: #181818; border: none; }
QMenuBar { padding: 2px 8px; border-bottom: 1px solid #2b2b2b; }
QMenuBar::item { padding: 5px 10px; background: transparent; }
QMenuBar::item:selected, QMenuBar::item:pressed { background: #303031; border-radius: 4px; }
QMenu { background: #252526; border: 1px solid #454545; border-radius: 5px; padding: 5px; }
QMenu::item { padding: 6px 28px 6px 20px; border-radius: 3px; }
QMenu::item:selected { background: #264f78; color: #ffffff; }
QMenu::item:disabled { color: #747474; }
QMenu::separator { height: 1px; background: #3c3c3c; margin: 5px 8px; }
QToolBar { spacing: 4px; padding: 4px 8px; border-bottom: 1px solid #2b2b2b; }
QToolButton { padding: 5px 9px; border: 1px solid transparent; border-radius: 4px; }
QToolButton:hover, QToolButton:pressed { background: #303031; }
QPushButton { background: #303031; border: 1px solid #454545; border-radius: 4px; padding: 5px 10px; }
QPushButton:hover { background: #3a3a3c; border-color: #606060; }
QPushButton:pressed { background: #252526; }
QPushButton:focus, QToolButton:focus { border: 1px solid #0078d4; }
QPushButton[primary="true"] { background: #0078d4; border-color: #0078d4; color: white; }
QPushButton[primary="true"]:hover { background: #1688df; }
QPushButton[primary="true"]:pressed { background: #0063b1; }
QPushButton:disabled { background: #242424; border-color: #343434; color: #747474; }
QLineEdit, QTextEdit, QPlainTextEdit, QDoubleSpinBox, QSpinBox, QComboBox {
    background: #252526; border: 1px solid #3c3c3c; border-radius: 4px;
    padding: 5px 7px; selection-background-color: #264f78; selection-color: #ffffff;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #0078d4; }
QLineEdit:disabled, QComboBox:disabled { color: #747474; background: #202020; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { width: 22px; border: none; }
QComboBox QAbstractItemView { background: #252526; border: 1px solid #454545; padding: 3px; outline: 0; selection-background-color: #264f78; }
QComboBox QAbstractItemView::item { min-height: 25px; }
QCheckBox { spacing: 7px; padding: 3px 0; }
QTabWidget::pane { border: none; background: #1f1f1f; }
QTabBar { background: #181818; }
QTabBar::tab { background: #181818; color: #9d9d9d; padding: 8px 13px; border-top: 2px solid transparent; border-right: 1px solid #2b2b2b; }
QTabBar::tab:selected { background: #1f1f1f; color: #eeeeee; border-top-color: #0078d4; }
QTabBar::tab:hover:!selected { background: #292929; }
QTableView, QTreeView, QListView { background: #1f1f1f; alternate-background-color: #232323; border: 1px solid #343434; selection-background-color: #264f78; selection-color: #ffffff; outline: 0; }
QTableView { gridline-color: #2e2e2e; }
QTableView::item { padding: 4px; }
QTreeView::item { padding: 4px 2px; }
QTreeView::item:hover, QListView::item:hover { background: #2b2d2e; }
QTreeView::item:selected, QListView::item:selected { background: #264f78; }
QHeaderView::section { background: #252526; color: #b8b8b8; padding: 6px 8px; border: none; border-bottom: 1px solid #343434; }
QTableCornerButton::section { background: #252526; border: none; }
QDockWidget { background: #181818; }
QDockWidget::title { background: #181818; color: #b8b8b8; padding: 8px 10px; border-bottom: 1px solid #2b2b2b; }
QWidget#sidebar, QWidget#agentPanel { background: #181818; }
QListWidget#navigation { background: #181818; border: none; }
QListWidget#navigation::item { padding: 7px 12px; border-left: 2px solid transparent; }
QListWidget#navigation::item:selected { background: #252526; color: #ffffff; border-left-color: #0078d4; }
QTreeWidget#projectTree { background: #181818; border: none; }
QLabel#sectionTitle { background: #1f1f1f; color: #eeeeee; padding: 9px 12px; border-bottom: 1px solid #343434; }
QLabel#sidebarHeading { color: #9d9d9d; padding: 10px 12px 5px; }
QLabel#muted { color: #9d9d9d; }
QLabel#notice { color: #c9aa78; }
QToolButton#disclosure { text-align: left; background: #252526; border: 1px solid #343434; padding: 6px 9px; }
QSplitter::handle { background: #2b2b2b; height: 4px; width: 4px; }
QSplitter::handle:hover { background: #0078d4; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle { background: #484848; border-radius: 4px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: #626262; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QStatusBar { border-top: 1px solid #343434; }
QStatusBar::item { border: none; }
QToolTip { background: #252526; color: #dddddd; border: 1px solid #454545; padding: 5px; }
QScrollArea { border: none; background: #1f1f1f; }
"""
