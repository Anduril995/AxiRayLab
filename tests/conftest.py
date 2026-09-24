import pytest


@pytest.fixture(autouse=True)
def isolated_user_data(monkeypatch, tmp_path):
    """所有测试及其Service子进程仅使用临时用户目录。"""
    monkeypatch.setenv('AXIRAYLAB_DATA_DIR', str(tmp_path / '用户数据'))
