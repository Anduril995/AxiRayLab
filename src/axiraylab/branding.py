"""品牌资源仅属于显示层，资源位置与启动目录无关。"""
import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QVBoxLayout

ASSETS = Path(__file__).resolve().parent / 'assets'
APP_ID = 'AxiRayLab.Desktop'


def app_icon():
    return QIcon(str(ASSETS / 'axiraylab.ico'))


def setup_branding():
    # 在创建主窗口之前设置任务栏身份，避免源码启动沿用 Python 的任务栏分组。
    if sys.platform == 'win32':
        result = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        if result < 0:
            raise OSError(f'设置Windows应用标识失败：{result}')
    QApplication.instance().setWindowIcon(app_icon())


def show_about(parent):
    dialog = QDialog(parent)
    dialog.setObjectName('aboutAxiRayLab')
    dialog.setWindowTitle('关于 AxiRayLab')
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setMinimumWidth(360)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 20)
    logo = QLabel()
    ratio = dialog.devicePixelRatioF()
    pixmap = QIcon(str(ASSETS / 'logo.png')).pixmap(round(200 * ratio), round(200 * ratio))
    pixmap.setDevicePixelRatio(ratio)
    logo.setPixmap(pixmap)
    logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
    logo.setAccessibleName('AxiRayLab 软件标识')
    layout.addWidget(logo)
    text = QLabel('AxiRayLab 1.0.0\n固定式卫星激光通信光路\n设计优化与装调修配工作台')
    text.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(text)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.button(QDialogButtonBox.StandardButton.Close).setText('关闭')
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.open()
    return dialog
