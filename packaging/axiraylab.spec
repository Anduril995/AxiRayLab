# 单一共享onedir；GUI无控制台，后台服务/计算保留标准管道。
from pathlib import Path
import os
from PyInstaller.utils.hooks import copy_metadata, collect_data_files

root = Path(SPECPATH).parent
# 构建只使用项目环境与系统目录，禁止从全局Conda PATH收集旧VC运行库。
os.environ['PATH'] = os.pathsep.join([str(root/'.venv/Scripts'), str(Path(os.environ['SystemRoot'])/'System32'), os.environ['SystemRoot']])
qt = root/'.venv/Lib/site-packages/PySide6'
vc_names = ['msvcp140.dll','msvcp140_1.dll','msvcp140_2.dll','msvcp140_codecvt_ids.dll','vcruntime140.dll','vcruntime140_1.dll','concrt140.dll']
datas = []
datas += [(str(root/'src/axiraylab/assets'), 'axiraylab/assets')]
datas += collect_data_files('optiland')
for package in ('optiland', 'prysm', 'pydantic', 'langgraph', 'langgraph-checkpoint', 'langgraph-checkpoint-sqlite'):
    datas += copy_metadata(package)
a = Analysis([str(root/'tools/entry.py')], pathex=[str(root/'src')], datas=datas,
    binaries=[(str(qt/name), '.') for name in vc_names],
    # OSQP通过importlib选择代数后端，显式收集CPU扩展以支持离线TIF。
    hiddenimports=['vtkmodules.vtkRenderingOpenGL2', 'vtkmodules.vtkInteractionStyle','optiland.database',
                   'osqp.ext_builtin'],
    excludes=['tkinter','IPython','jupyter','notebook','torch','tensorflow','pytest','ruff',
              'numpy.tests','scipy.tests','matplotlib.tests','pandas.tests'])
# Qt6在Windows11使用系统ICU API；不得打包PATH中Poppler的同名非兼容icuuc.dll。
a.binaries = [entry for entry in a.binaries if Path(entry[0]).name.lower() not in {'icuuc.dll','icuin.dll','icudt.dll'}]
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name='AxiRayLab', console=False,
          icon=str(root/'src/axiraylab/assets/axiraylab.ico'))
service = EXE(pyz, a.scripts, [], exclude_binaries=True, name='AxiRayService', console=True)
compute = EXE(pyz, a.scripts, [], exclude_binaries=True, name='AxiRayCompute', console=True)
coll = COLLECT(gui, service, compute, a.binaries, a.datas, name='AxiRayLab', strip=False, upx=False)
