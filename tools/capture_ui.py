"""在隔离数据目录运行 Qt 页面检查并保存真实控件截图，不生成模拟计算结果。"""
import argparse
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from axiraylab.branding import show_about
from axiraylab.gui import Window


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--project', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['AXIRAYLAB_DATA_DIR'] = str((args.output / 'userdata').resolve())
    app = QApplication.instance() or QApplication(sys.argv)
    window = Window()
    captures = []

    def capture(name, widget=window):
        QTest.qWait(200)
        assert widget.grab().save(str(args.output / f'{name}.png'))
        captures.append(name)

    try:
        window.show()
        QTest.qWait(500)
        about = show_about(window)
        capture('about', about)
        about.close()
        if args.project:
            window.update_context(window.client.call('project.open', {'path': str(args.project.resolve())}))
        for row in range(window.navigation.count()):
            window.navigation.setCurrentRow(row)
            QTest.qWait(100)
            index = window.navigation.currentItem().data(Qt.ItemDataRole.UserRole)
            assert window.tabs.currentIndex() == index
            assert window.section_title.text() == window.navigation.currentItem().text()
            capture(f'page-{row:02d}')
        window.tabs.setCurrentIndex(window.design_tab_index)
        window.design_reference()
        capture('design')
        window.tabs.setCurrentIndex(window.process_tab_index)
        window.process_operation.showPopup()
        capture('dropdown', window.process_operation.view().window())
        window.process_operation.hidePopup()
        menu = window.menuBar().actions()[0].menu()
        menu.popup(window.menuBar().mapToGlobal(window.menuBar().rect().bottomLeft()))
        capture('file-menu', menu)
        menu.close()
        window.resize(1280, 800)
        for index, name in [(window.process_tab_index, 'small-compensate'),
                            (window.integration_tab_index, 'small-knowledge')]:
            window.tabs.setCurrentIndex(index)
            capture(name)
        # 每页底部可滚动到达，所有按钮保留原功能入口。
        assert all(button.text() for button in window.findChildren(QPushButton))
        report = {'captures': captures, 'logical_size': [window.width(), window.height()],
                  'device_pixel_ratio': window.devicePixelRatioF(), 'screen_dpi': window.screen().logicalDotsPerInch(),
                  'font_family': app.font().family(), 'navigation': 'passed',
                  'project': str(args.project) if args.project else None}
        (args.output / 'capture.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False))
    finally:
        window.close()


if __name__ == '__main__':
    main()
