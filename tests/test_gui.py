from PySide6.QtCore import Qt

from axiraylab.gui import Window


def test_branding_resources_and_about_from_other_directory(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog, QLabel, QToolButton

    monkeypatch.chdir(tmp_path)
    window = Window()
    qtbot.addWidget(window)
    try:
        window.show()
        assert {size.width() for size in window.windowIcon().availableSizes()} == {16, 20, 24, 32, 40, 48, 64, 128, 256}
        brand = window.findChild(QToolButton, 'brandButton')
        qtbot.mouseClick(brand, Qt.MouseButton.LeftButton)
        dialog = window.findChild(QDialog, 'aboutAxiRayLab')
        assert dialog.isVisible()
        assert any(not label.pixmap().isNull() for label in dialog.findChildren(QLabel))
        dialog.close()
    finally:
        window.close()


def test_workbench_navigation_and_layout_recovery(qtbot):
    """导航与计算后自动切页双向同步，关闭面板后可用菜单恢复。"""
    window = Window()
    qtbot.addWidget(window)
    try:
        window.resize(1280, 800)
        window.show()
        for row in range(window.navigation.count()):
            item = window.navigation.item(row)
            qtbot.mouseClick(window.navigation.viewport(), Qt.MouseButton.LeftButton,
                             pos=window.navigation.visualItemRect(item).center())
            assert window.tabs.currentIndex() == item.data(Qt.ItemDataRole.UserRole)
            assert window.section_title.text() == item.text()
        window.tabs.setCurrentIndex(window.process_tab_index)
        assert window.navigation.currentItem().data(Qt.ItemDataRole.UserRole) == window.process_tab_index
        assert window.process_summary.isVisible()
        assert window.process_splitter.sizes()[1] > window.process_splitter.sizes()[0]
        window.process_operation.setFocus()
        qtbot.keyClick(window.process_operation, Qt.Key.Key_Down)
        assert window.process_operation.currentText() == 'compensate.solve'
        window.agent_dock.close()
        assert not window.agent_dock.isVisible()
        next(action for action in window.view_menu.actions() if action.text() == '恢复默认布局').trigger()
        assert window.agent_dock.isVisible()
        window.tabs.setCurrentIndex(window.neutral_tab_index)
        assert not window.system_text.isVisible()
        qtbot.mouseClick(window.system_details, Qt.MouseButton.LeftButton)
        assert window.system_text.isVisible()
    finally:
        window.close()


def test_knowledge_review_search_and_evidence_buttons(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    path = tmp_path/'资料.md'
    path.write_text('# 本地测试\n\n支撑去除通过 system.trace 复核。', encoding='utf-8')
    window = Window()
    qtbot.addWidget(window)
    try:
        context = window.client.call('project.create_system', {'path': str(tmp_path/'knowledge')})
        window.update_context(context)
        window.show()
        panel = window.integration
        window.tabs.setCurrentIndex(window.integration_tab_index)
        monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
        panel.preview()
        qtbot.waitUntil(lambda: panel.previewed is not None, timeout=15000)
        panel.owner.setText('TEST_FIXTURE')
        panel.revision.setText('v1')
        qtbot.mouseClick(panel.import_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(panel.assets) == 1, timeout=15000)
        assert panel.assets[0]['review_status'] == 'QUARANTINED'
        panel.license.setText('TEST_ONLY')
        panel.notes.setText('自有测试内容，批准本地检索')
        panel.license_text.setPlainText('仅供回归验收的自有参考资料')
        qtbot.mouseClick(panel.review_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: panel.assets[0]['review_status'] == 'APPROVED', timeout=15000)
        panel.setCurrentIndex(1)
        panel.query.setText('支撑去除')
        qtbot.mouseClick(panel.search_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: panel.last_search is not None, timeout=15000)
        assert panel.last_search['hits'] and 'L3-L3' in panel.search_text.toPlainText()
        panel.setCurrentIndex(2)
        qtbot.mouseClick(panel.report_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: panel.last_report is not None, timeout=15000)
        assert panel.last_report['active_revision'] == 0
        assert panel.last_report['capabilities']['review_mode'] == 'SINGLE_USER_REVIEW'
        context = window.client.call('project.create_system', {'path': str(tmp_path/'other')})
        window.update_context(context)
        assert not panel.assets and not panel.search_text.toPlainText()
        backup = window.client.call('project.backup', {'path': str(tmp_path/'same-id-copy')})
        panel.search_text.setPlainText('旧目录查询结果')
        copied = window.client.call('project.open', {'path': backup['path']})
        assert copied['project']['id'] == context['project']['id']
        window.update_context(copied)
        assert not panel.search_text.toPlainText()
    finally:
        window.close()


def test_measurement_estimate_and_compensate_buttons(qtbot, tmp_path):
    window = Window()
    qtbot.addWidget(window)
    try:
        context = window.client.call('project.create_compensation', {'path': str(tmp_path/'compensate')})
        window.update_context(context)
        window.show()
        window.tabs.setCurrentIndex(window.process_tab_index)
        window.reference_measurement()
        qtbot.waitUntil(lambda: bool(window.context.get('measurements')), timeout=15000)
        window.estimate_template()
        qtbot.mouseClick(window.process_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(window.process_refs), timeout=60000)
        assert window.last_result['calculation']['gate'] == 'IDENTIFIED'
        window.compensate_template()
        qtbot.mouseClick(window.process_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.last_result['calculation'].get('kind') == 'COMPENSATE_RESULT', timeout=60000)
        assert window.last_result['calculation']['feasible']
        assert window.last_result['proposal_id']
        assert window.client.call('project.get_context')['project']['active_revision'] == 0
    finally:
        window.close()


def test_design_button_uses_reviewable_service_result(qtbot, tmp_path):
    window = Window()
    qtbot.addWidget(window)
    try:
        context = window.client.call('project.create_system', {'path': str(tmp_path/'design')})
        window.update_context(context)
        assert 'UNQUALIFIED_REFERENCE' not in window.system_text.toPlainText()
        window.show()
        window.tabs.setCurrentIndex(window.design_tab_index)
        window.design_reference()
        assert window.design_table.rowCount() == 4
        qtbot.mouseClick(window.design_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.last_result is not None, timeout=90000)
        assert window.last_result['calculation']['feasible']
        assert window.last_result['proposal_id']
        assert window.client.call('project.get_context')['project']['active_revision'] == 0
        assert window.last_result['calculation']['qualification'] == 'UNQUALIFIED_REFERENCE'
        assert 'UNQUALIFIED_REFERENCE' not in window.design_summary.toPlainText()
        assert 'evaluations' in window.design_summary.toPlainText()
    finally:
        window.close()


def test_trace_button_uses_same_service(qtbot,tmp_path):
    window=Window()
    qtbot.addWidget(window)
    try:
        context=window.client.call('project.create',{'path':str(tmp_path/'GUI 中文.olm')})
        window.update_context(context)
        window.show()
        qtbot.mouseClick(window.trace_button,Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda:window.last_result is not None,timeout=60000)
        displayed=window.last_result['calculation']['metrics']
        direct=window.client.run('optics.trace',revision=0)['calculation']['metrics']
        assert displayed==direct
        assert window.result_table.rowCount()==2
        assert window.prompt.toPlainText().startswith('请分析')
    finally:
        window.close()


def test_user_settings_saved_through_service(qtbot, tmp_path):
    window = Window()
    qtbot.addWidget(window)
    try:
        window.show()
        qtbot.waitUntil(lambda: window.user_settings is not None, timeout=15000)
        window.tabs.setCurrentIndex(window.tabs.count() - 1)
        window.project_directory.setText(str(tmp_path))
        qtbot.mouseClick(window.save_settings_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.user_settings['revision'] == 1, timeout=15000)
        assert window.client.call('settings.get')['settings']['project_directory'] == str(tmp_path)
        assert window.context is None
        assert window.provider.currentText() == 'QWEN_LOCAL'
    finally:
        window.close()
    reopened = Window()
    qtbot.addWidget(reopened)
    try:
        qtbot.waitUntil(lambda: reopened.user_settings is not None, timeout=15000)
        assert reopened.default_project_directory() == str(tmp_path)
        assert reopened.context is None
    finally:
        reopened.close()


def test_system_wave_button_has_real_resources(qtbot, tmp_path):
    window = Window()
    qtbot.addWidget(window)
    try:
        context = window.client.call('project.create_system', {'path': str(tmp_path/'wave')})
        window.update_context(context)
        window.show()
        window.tabs.setCurrentIndex(window.neutral_tab_index)
        qtbot.mouseClick(window.system_wave_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.last_result is not None, timeout=90000)
        result = window.last_result['calculation']
        direct = window.client.run('system.evaluate', {'channel_id': 'CH1550'}, revision=0)['calculation']
        assert result['wave'] == direct['wave']
        assert len(result['resources']) == 11
        assert window.wave_plot.items()
        assert window.context['project']['active_revision'] == 0
    finally:
        window.close()
